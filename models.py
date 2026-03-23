from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from datetime import datetime

db = SQLAlchemy()

class User(UserMixin, db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(10), default="warden")  # 'warden' or 'admin'

class Student(UserMixin, db.Model):
    __tablename__ = 'students'
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    room_number = db.Column(db.String(10), nullable=False)
    parent_phone = db.Column(db.String(20), nullable=False)

    # WebAuthn passkey details
    webauthn_id = db.Column(db.String(255), nullable=True)
    credential_id = db.Column(db.String(500), nullable=True)
    public_key = db.Column(db.Text, nullable=True)
    sign_count = db.Column(db.Integer, default=0)

    # Face ID data (base64 encoded face image)
    face_data = db.Column(db.Text, nullable=True)

    attendances = db.relationship('AttendanceRecord', backref='student', lazy=True)
    complaints = db.relationship('Complaint', backref='student', lazy=True)
    leave_applications = db.relationship('LeaveApplication', backref='student', lazy=True)

    @property
    def role(self):
        return "student"

class AttendanceRecord(db.Model):
    __tablename__ = 'attendance'
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey('students.id'), nullable=False)
    date_str = db.Column(db.String(20), nullable=False)  # e.g. "2023-11-20"
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    status = db.Column(db.String(20), default="Present")
    ip_address = db.Column(db.String(50), nullable=True)
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    marked_by = db.Column(db.String(20), default="student")  # 'student' or 'warden'

class Complaint(db.Model):
    __tablename__ = 'complaints'
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey('students.id'), nullable=False)
    subject = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(20), default="pending")  # pending, resolved
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    resolved_at = db.Column(db.DateTime, nullable=True)
    warden_response = db.Column(db.Text, nullable=True)

class LeaveApplication(db.Model):
    __tablename__ = 'leave_applications'
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey('students.id'), nullable=False)
    reason = db.Column(db.Text, nullable=False)
    from_date = db.Column(db.String(20), nullable=False)
    to_date = db.Column(db.String(20), nullable=False)
    status = db.Column(db.String(20), default="pending")  # pending, approved, rejected
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    approved_at = db.Column(db.DateTime, nullable=True)
    gate_pass_code = db.Column(db.String(50), nullable=True)  # Unique code for gate pass

class Announcement(db.Model):
    __tablename__ = 'announcements'
    id = db.Column(db.Integer, primary_key=True)
    warden_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    message = db.Column(db.Text, nullable=False)
    is_urgent = db.Column(db.Boolean, default=False)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    warden = db.relationship('User', backref='announcements')

class MessMenu(db.Model):
    __tablename__ = 'mess_menu'
    id = db.Column(db.Integer, primary_key=True)
    day = db.Column(db.String(20), nullable=False)  # Monday, Tuesday, etc.
    breakfast = db.Column(db.String(255), nullable=False, default="")
    lunch = db.Column(db.String(255), nullable=False, default="")
    snacks = db.Column(db.String(255), nullable=False, default="")
    dinner = db.Column(db.String(255), nullable=False, default="")
