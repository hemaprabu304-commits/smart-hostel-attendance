import os
import json
import base64
import uuid
import ipaddress
from datetime import datetime, time as dt_time, timedelta
import math
from functools import wraps

from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session, abort
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from dotenv import load_dotenv
from werkzeug.middleware.proxy_fix import ProxyFix
from webauthn import (
    generate_registration_options,
    verify_registration_response,
    generate_authentication_options,
    verify_authentication_response,
    options_to_json,
    base64url_to_bytes
)
from webauthn.helpers.structs import (
    RegistrationCredential,
    AuthenticationCredential,
    AuthenticatorSelectionCriteria,
    UserVerificationRequirement,
    ResidentKeyRequirement,
    AuthenticatorAttachment,
)

from models import db, User, Student, AttendanceRecord, Complaint, LeaveApplication, Announcement, MessMenu

load_dotenv()

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'super_secret_dev_key')
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///attendance.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db.init_app(app)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'index'

RP_NAME = "ESEC Hostel Attendance"

# ========== NETWORK RESTRICTION CONFIG ==========
# Hostel WiFi subnet(s) - students can ONLY access from these networks
# Add your college hostel WiFi subnets here
HOSTEL_WIFI_SUBNETS = [
    "172.16.0.0/12",   # Common private range
    "192.168.0.0/16",  # Common private range  
    "10.0.0.0/8",      # Common private range
    "127.0.0.0/8",     # Localhost for development
]

def is_hostel_wifi(ip_str):
    """Check if an IP address belongs to the hostel WiFi network."""
    try:
        ip = ipaddress.ip_address(ip_str)
        for subnet_str in HOSTEL_WIFI_SUBNETS:
            subnet = ipaddress.ip_network(subnet_str, strict=False)
            if ip in subnet:
                return True
        return False
    except ValueError:
        return False

def student_network_required(f):
    """Decorator: Students must be on hostel WiFi. Wardens can access from anywhere."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if current_user.is_authenticated and getattr(current_user, 'role', '') == 'student':
            client_ip = request.remote_addr
            if not is_hostel_wifi(client_ip):
                flash("⚠️ Access Denied: You must be connected to the hostel WiFi to use this application.")
                return render_template('network_error.html'), 403
        return f(*args, **kwargs)
    return decorated_function


def get_rp_id():
    return request.host.split(':')[0]

def get_origin():
    return request.url_root.rstrip('/')

HOSTEL_LAT = float(os.environ.get('HOSTEL_LATITUDE', 11.3413))
HOSTEL_LON = float(os.environ.get('HOSTEL_LONGITUDE', 77.7172))
ALLOWED_RADIUS = float(os.environ.get('HOSTEL_ALLOWED_RADIUS_METERS', 500))
START_HOUR = int(os.environ.get('ATTENDANCE_START_HOUR', 18))
END_HOUR = int(os.environ.get('ATTENDANCE_END_HOUR', 22))

def haversine_distance(lat1, lon1, lat2, lon2):
    R = 6371000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    a = math.sin(delta_phi / 2.0) ** 2 + \
        math.cos(phi1) * math.cos(phi2) * \
        math.sin(delta_lambda / 2.0) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c

def get_ist_now():
    """Get current time in IST (UTC+5:30)."""
    return datetime.utcnow() + timedelta(hours=5, minutes=30)

@login_manager.user_loader
def load_user(user_id):
    user = User.query.get(user_id)
    if user:
        return user
    return Student.query.get(user_id)

# ================= PUBLIC ROUTES =================
@app.route('/')
def index():
    return render_template('index.html')

# ================= STUDENT ROUTES =================
@app.route('/student/login', methods=['GET', 'POST'])
def student_login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        student = Student.query.filter_by(username=username).first()
        if student and student.password == password:
            login_user(student)
            # If biometric not enrolled, force setup first
            if not student.credential_id:
                return redirect(url_for('student_setup'))
            return redirect(url_for('student_dashboard'))
        flash('Invalid credentials')
    return render_template('student/login.html')

@app.route('/student/dashboard')
@login_required
@student_network_required
def student_dashboard():
    if getattr(current_user, 'role', '') != 'student':
        return redirect(url_for('index'))

    # Force biometric setup if not enrolled
    if not current_user.credential_id:
        flash('⚠️ Please complete biometric enrollment first.')
        return redirect(url_for('student_setup'))

    ist_now = get_ist_now()
    today_str = ist_now.strftime("%Y-%m-%d")

    # Today's attendance
    today_record = AttendanceRecord.query.filter_by(
        student_id=current_user.id, date_str=today_str
    ).first()

    # Attendance stats
    all_records = AttendanceRecord.query.filter_by(student_id=current_user.id).all()
    total_present = len(all_records)

    # Calculate total days since student was added (approximate)
    unique_dates = set(r.date_str for r in all_records)
    total_present = len(unique_dates)
    # We'll calculate from the first record or show 0
    # For simplicity, count unique dates from all attendance records in system
    all_dates = db.session.query(AttendanceRecord.date_str).distinct().all()
    total_days = len(all_dates) if all_dates else 0
    total_absent = max(0, total_days - total_present)

    # Active announcements
    announcements = Announcement.query.filter_by(is_active=True).order_by(
        Announcement.created_at.desc()
    ).all()

    # Mess menu
    days_order = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
    mess_menu = MessMenu.query.all()
    menu_dict = {m.day: m for m in mess_menu}
    today_day = ist_now.strftime("%A")

    # Leave applications
    leave_apps = LeaveApplication.query.filter_by(student_id=current_user.id).order_by(
        LeaveApplication.created_at.desc()
    ).all()

    # Approved gate passes (active)
    gate_passes = LeaveApplication.query.filter_by(
        student_id=current_user.id, status='approved'
    ).order_by(LeaveApplication.approved_at.desc()).all()

    # Recent complaints
    complaints = Complaint.query.filter_by(student_id=current_user.id).order_by(
        Complaint.created_at.desc()
    ).all()

    # Need biometric setup?
    needs_setup = not current_user.credential_id

    return render_template('student/dashboard.html',
        today_record=today_record,
        total_present=total_present,
        total_absent=total_absent,
        total_days=total_days,
        announcements=announcements,
        menu_dict=menu_dict,
        days_order=days_order,
        today_day=today_day,
        leave_apps=leave_apps,
        gate_passes=gate_passes,
        complaints=complaints,
        needs_setup=needs_setup,
        ist_now=ist_now
    )

@app.route('/student/setup')
@login_required
@student_network_required
def student_setup():
    if getattr(current_user, 'role', '') != 'student':
        return redirect(url_for('index'))
    return render_template('student/setup.html')

@app.route('/student/complaint', methods=['POST'])
@login_required
@student_network_required
def student_complaint():
    if getattr(current_user, 'role', '') != 'student':
        return redirect(url_for('index'))

    subject = request.form.get('subject', '').strip()
    description = request.form.get('description', '').strip()

    if not subject or not description:
        flash('Please fill in all fields for your complaint.')
        return redirect(url_for('student_dashboard'))

    complaint = Complaint(
        student_id=current_user.id,
        subject=subject,
        description=description
    )
    db.session.add(complaint)
    db.session.commit()
    flash('✅ Your complaint has been submitted successfully!')
    return redirect(url_for('student_dashboard'))

@app.route('/student/leave', methods=['POST'])
@login_required
@student_network_required
def student_leave():
    if getattr(current_user, 'role', '') != 'student':
        return redirect(url_for('index'))

    reason = request.form.get('reason', '').strip()
    from_date = request.form.get('from_date', '').strip()
    to_date = request.form.get('to_date', '').strip()

    if not reason or not from_date or not to_date:
        flash('Please fill in all fields for your leave application.')
        return redirect(url_for('student_dashboard'))

    leave = LeaveApplication(
        student_id=current_user.id,
        reason=reason,
        from_date=from_date,
        to_date=to_date
    )
    db.session.add(leave)
    db.session.commit()
    flash('✅ Leave application submitted successfully!')
    return redirect(url_for('student_dashboard'))

# ================= WARDEN ROUTES =================
@app.route('/warden/login', methods=['GET', 'POST'])
def warden_login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        warden = User.query.filter_by(username=username).first()
        if warden and warden.password == password:
            login_user(warden)
            return redirect(url_for('warden_dashboard'))
        flash('Invalid credentials')
    return render_template('warden/login.html')

@app.route('/warden/dashboard')
@login_required
def warden_dashboard():
    if getattr(current_user, 'role', '') != 'warden':
        return redirect(url_for('index'))

    ist_now = get_ist_now()
    today_str = ist_now.strftime("%Y-%m-%d")
    records = AttendanceRecord.query.filter_by(date_str=today_str).all()
    students = Student.query.all()

    present_ids = [r.student_id for r in records]
    present_students = [s for s in students if s.id in present_ids]
    absent_students = [s for s in students if s.id not in present_ids]

    # Pending complaints
    pending_complaints = Complaint.query.filter_by(status='pending').order_by(
        Complaint.created_at.desc()
    ).all()

    # Pending leave applications
    pending_leaves = LeaveApplication.query.filter_by(status='pending').order_by(
        LeaveApplication.created_at.desc()
    ).all()

    # Active announcements
    announcements = Announcement.query.filter_by(is_active=True).order_by(
        Announcement.created_at.desc()
    ).all()

    return render_template('warden/dashboard.html',
        records=records,
        present_students=present_students,
        absent=absent_students,
        total=len(students),
        pending_complaints=pending_complaints,
        pending_leaves=pending_leaves,
        announcements=announcements,
        ist_now=ist_now,
        students=students
    )

@app.route('/warden/students', methods=['GET', 'POST'])
@login_required
def warden_students():
    if getattr(current_user, 'role', '') != 'warden':
        return redirect(url_for('index'))
    if request.method == 'POST':
        s = Student(
            username=request.form.get('username'),
            password=request.form.get('password'),
            name=request.form.get('name'),
            room_number=request.form.get('room_number'),
            parent_phone=request.form.get('parent_phone'),
            webauthn_id=os.urandom(32).hex()
        )
        db.session.add(s)
        db.session.commit()
        flash("✅ Student added successfully!")
        return redirect(url_for('warden_students'))

    students = Student.query.all()
    return render_template('warden/students.html', students=students)

@app.route('/warden/delete_student/<int:student_id>', methods=['POST'])
@login_required
def warden_delete_student(student_id):
    if getattr(current_user, 'role', '') != 'warden':
        return redirect(url_for('index'))
    student = Student.query.get_or_404(student_id)
    # Delete related records
    AttendanceRecord.query.filter_by(student_id=student_id).delete()
    Complaint.query.filter_by(student_id=student_id).delete()
    LeaveApplication.query.filter_by(student_id=student_id).delete()
    db.session.delete(student)
    db.session.commit()
    flash(f"Student {student.name} removed.")
    return redirect(url_for('warden_students'))

@app.route('/warden/mark_attendance/<int:student_id>', methods=['POST'])
@login_required
def warden_mark_attendance(student_id):
    """Warden marks attendance for a student who has network issues."""
    if getattr(current_user, 'role', '') != 'warden':
        return redirect(url_for('index'))

    ist_now = get_ist_now()
    today_str = ist_now.strftime("%Y-%m-%d")
    existing = AttendanceRecord.query.filter_by(student_id=student_id, date_str=today_str).first()
    if not existing:
        record = AttendanceRecord(
            student_id=student_id,
            date_str=today_str,
            status="Present",
            marked_by="warden",
            ip_address=request.remote_addr
        )
        db.session.add(record)
        db.session.commit()
        student = Student.query.get(student_id)
        flash(f"✅ Attendance marked for {student.name} by warden.")
    else:
        flash("Attendance already marked for this student today.")
    return redirect(url_for('warden_dashboard'))

@app.route('/warden/resolve_complaint/<int:complaint_id>', methods=['POST'])
@login_required
def warden_resolve_complaint(complaint_id):
    if getattr(current_user, 'role', '') != 'warden':
        return redirect(url_for('index'))

    complaint = Complaint.query.get_or_404(complaint_id)
    response = request.form.get('response', '').strip()
    complaint.status = 'resolved'
    complaint.resolved_at = datetime.utcnow()
    complaint.warden_response = response if response else "Resolved by warden."
    db.session.commit()
    flash("✅ Complaint resolved.")
    return redirect(url_for('warden_dashboard'))

@app.route('/warden/approve_leave/<int:leave_id>', methods=['POST'])
@login_required
def warden_approve_leave(leave_id):
    if getattr(current_user, 'role', '') != 'warden':
        return redirect(url_for('index'))

    leave = LeaveApplication.query.get_or_404(leave_id)
    leave.status = 'approved'
    leave.approved_at = datetime.utcnow()
    leave.gate_pass_code = f"GP-{uuid.uuid4().hex[:8].upper()}"
    db.session.commit()
    flash(f"✅ Leave approved. Gate pass issued: {leave.gate_pass_code}")
    return redirect(url_for('warden_dashboard'))

@app.route('/warden/reject_leave/<int:leave_id>', methods=['POST'])
@login_required
def warden_reject_leave(leave_id):
    if getattr(current_user, 'role', '') != 'warden':
        return redirect(url_for('index'))

    leave = LeaveApplication.query.get_or_404(leave_id)
    leave.status = 'rejected'
    db.session.commit()
    flash("Leave application rejected.")
    return redirect(url_for('warden_dashboard'))

@app.route('/warden/announcement', methods=['POST'])
@login_required
def warden_announcement():
    if getattr(current_user, 'role', '') != 'warden':
        return redirect(url_for('index'))

    title = request.form.get('title', '').strip()
    message = request.form.get('message', '').strip()
    is_urgent = request.form.get('is_urgent') == 'on'

    if not title or not message:
        flash('Please fill in title and message for the announcement.')
        return redirect(url_for('warden_dashboard'))

    ann = Announcement(
        warden_id=current_user.id,
        title=title,
        message=message,
        is_urgent=is_urgent
    )
    db.session.add(ann)
    db.session.commit()
    flash("✅ Announcement posted successfully!")
    return redirect(url_for('warden_dashboard'))

@app.route('/warden/delete_announcement/<int:ann_id>', methods=['POST'])
@login_required
def warden_delete_announcement(ann_id):
    if getattr(current_user, 'role', '') != 'warden':
        return redirect(url_for('index'))
    ann = Announcement.query.get_or_404(ann_id)
    ann.is_active = False
    db.session.commit()
    flash("Announcement removed.")
    return redirect(url_for('warden_dashboard'))

@app.route('/warden/mess_menu', methods=['GET', 'POST'])
@login_required
def warden_mess_menu():
    if getattr(current_user, 'role', '') != 'warden':
        return redirect(url_for('index'))

    days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']

    if request.method == 'POST':
        for day in days:
            existing = MessMenu.query.filter_by(day=day).first()
            if not existing:
                existing = MessMenu(day=day)
                db.session.add(existing)
            existing.breakfast = request.form.get(f'{day}_breakfast', '')
            existing.lunch = request.form.get(f'{day}_lunch', '')
            existing.snacks = request.form.get(f'{day}_snacks', '')
            existing.dinner = request.form.get(f'{day}_dinner', '')
        db.session.commit()
        flash("✅ Mess menu updated!")
        return redirect(url_for('warden_mess_menu'))

    menu = MessMenu.query.all()
    menu_dict = {m.day: m for m in menu}
    return render_template('warden/mess_menu.html', days=days, menu_dict=menu_dict)

@app.route('/warden/notify', methods=['POST'])
@login_required
def warden_notify():
    ist_now = get_ist_now()
    today_str = ist_now.strftime("%Y-%m-%d")
    records = AttendanceRecord.query.filter_by(date_str=today_str).all()
    present_ids = [r.student_id for r in records]
    absent_students = Student.query.filter(~Student.id.in_(present_ids)).all()

    print("MOCK - Sending SMS to parents:")
    for a in absent_students:
        print(f"To: {a.parent_phone} - 'Student {a.name} (Room {a.room_number}) is absent.'")

    flash(f"Sent absentee alerts for {len(absent_students)} students.")
    return redirect(url_for('warden_dashboard'))


# ================= FACE CAPTURE API =================
@app.route('/api/save_face', methods=['POST'])
@login_required
def save_face():
    """Save face capture data for the student during enrollment."""
    if not isinstance(current_user, Student):
        return jsonify({"error": "Unauthorized"}), 401

    data = request.json
    face_data = data.get('face_data', '')

    if not face_data:
        return jsonify({"success": False, "error": "No face data provided"}), 400

    current_user.face_data = face_data
    db.session.commit()
    return jsonify({"success": True, "message": "Face data saved successfully"})


# ================= WEBAUTHN / BIOMETRIC API =================
@app.route('/api/webauthn/register/generate', methods=['POST'])
@login_required
def register_generate():
    if not isinstance(current_user, Student):
        return jsonify({"error": "Unauthorized"}), 401

    options = generate_registration_options(
        rp_id=get_rp_id(),
        rp_name=RP_NAME,
        user_id=current_user.webauthn_id.encode('utf-8'),
        user_name=current_user.username,
        user_display_name=current_user.name,
        authenticator_selection=AuthenticatorSelectionCriteria(
            authenticator_attachment=AuthenticatorAttachment.PLATFORM,
            user_verification=UserVerificationRequirement.REQUIRED,
            resident_key=ResidentKeyRequirement.REQUIRED
        )
    )
    session['challenge'] = options.challenge
    return options_to_json(options)

@app.route('/api/webauthn/register/verify', methods=['POST'])
@login_required
def register_verify():
    if not isinstance(current_user, Student):
        return jsonify({"error": "Unauthorized"}), 401

    credential = request.json
    challenge = session.get('challenge')

    try:
        verification = verify_registration_response(
            credential=credential,
            expected_challenge=base64url_to_bytes(challenge),
            expected_rp_id=get_rp_id(),
            expected_origin=get_origin()
        )
        current_user.credential_id = base64.b64encode(verification.credential_id).decode('utf-8')
        current_user.public_key = base64.b64encode(verification.credential_public_key).decode('utf-8')
        current_user.sign_count = verification.sign_count
        db.session.commit()
        return jsonify({"success": True})
    except Exception as e:
        print("Registration Error:", e)
        return jsonify({"success": False, "error": str(e)}), 400

@app.route('/api/webauthn/auth/generate', methods=['POST'])
@login_required
def auth_generate():
    try:
        data = request.json
        lat = float(data.get('latitude', 0))
        lon = float(data.get('longitude', 0))

        dist = haversine_distance(lat, lon, HOSTEL_LAT, HOSTEL_LON)
        if dist > ALLOWED_RADIUS:
            return jsonify({"error": f"You are outside the hostel! ({int(dist)}m away)"}), 403

        ist_now = get_ist_now()
        now_hour = ist_now.hour
        if now_hour < START_HOUR or now_hour >= END_HOUR:
            return jsonify({"error": f"Attendance is only open between {START_HOUR}:00 and {END_HOUR}:00"}), 403

        options = generate_authentication_options(
            rp_id=get_rp_id(),
            allow_credentials=[],
            user_verification=UserVerificationRequirement.REQUIRED,
        )
        session['auth_challenge'] = options.challenge
        session['attendance_context'] = {
            'lat': lat, 'lon': lon, 'ip': request.remote_addr
        }

        return options_to_json(options)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": str(e)}), 400

@app.route('/api/webauthn/auth/verify', methods=['POST'])
@login_required
def auth_verify():
    credential = request.json
    challenge = session.get('auth_challenge')
    ctx = session.get('attendance_context', {})

    try:
        verification = verify_authentication_response(
            credential=credential,
            expected_challenge=base64url_to_bytes(challenge),
            expected_rp_id=get_rp_id(),
            expected_origin=get_origin(),
            credential_public_key=base64.b64decode(current_user.public_key),
            credential_current_sign_count=current_user.sign_count,
        )
        current_user.sign_count = verification.new_sign_count

        ist_now = get_ist_now()
        today_str = ist_now.strftime("%Y-%m-%d")
        record = AttendanceRecord.query.filter_by(student_id=current_user.id, date_str=today_str).first()
        if not record:
            record = AttendanceRecord(
                student_id=current_user.id,
                date_str=today_str,
                status="Present",
                ip_address=ctx.get('ip'),
                latitude=ctx.get('lat'),
                longitude=ctx.get('lon'),
                marked_by="student"
            )
            db.session.add(record)
        db.session.commit()
        return jsonify({"success": True})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 400

@app.route('/logout')
def logout():
    logout_user()
    return redirect(url_for('index'))

# ================= INIT =================
def init_db():
    with app.app_context():
        db.create_all()
        # Seed default warden (admin)
        if not User.query.filter_by(username="admin").first():
            admin = User(username="admin", password="admin123", role="warden")
            db.session.add(admin)
            db.session.commit()

        # Seed default mess menu if empty
        if not MessMenu.query.first():
            days_menu = {
                'Monday': ('Idli, Sambar, Chutney', 'Rice, Dal, Chicken Curry', 'Tea, Biscuits', 'Chapati, Paneer, Rice'),
                'Tuesday': ('Dosa, Chutney, Coffee', 'Rice, Rasam, Fish Fry', 'Juice, Samosa', 'Rice, Egg Curry, Dal'),
                'Wednesday': ('Pongal, Vada, Chutney', 'Rice, Sambar, Curd', 'Tea, Bread Pakora', 'Biryani, Raita'),
                'Thursday': ('Poori, Potato Curry', 'Rice, Dal, Chicken 65', 'Milk, Buns', 'Chapati, Veg Kurma, Rice'),
                'Friday': ('Upma, Chutney, Tea', 'Rice, Rasam, Fish Curry', 'Coffee, Cookies', 'Fried Rice, Gobi Manchurian'),
                'Saturday': ('Idli, Vada, Sambar', 'Rice, Sambar, Egg Roast', 'Tea, Banana', 'Chapati, Dal Fry, Rice'),
                'Sunday': ('Bread, Omelette, Milk', 'Chicken Biryani, Raita', 'Juice, Snacks', 'Rice, Sambar, Curd'),
            }
            for day, (b, l, s, d) in days_menu.items():
                menu = MessMenu(day=day, breakfast=b, lunch=l, snacks=s, dinner=d)
                db.session.add(menu)
            db.session.commit()

if __name__ == '__main__':
    init_db()
    ssl_cert = os.path.join(os.path.dirname(__file__), 'cert.pem')
    ssl_key = os.path.join(os.path.dirname(__file__), 'key.pem')
    if os.path.exists(ssl_cert) and os.path.exists(ssl_key):
        app.run(debug=True, host="0.0.0.0", port=5000, ssl_context=(ssl_cert, ssl_key))
    else:
        print("WARNING: SSL certs not found. Run gen_cert.py first for HTTPS support.")
        app.run(debug=True, host="0.0.0.0", port=5000)
