"""Generate a self-signed SSL certificate for local HTTPS."""
import subprocess, os

cert_file = os.path.join(os.path.dirname(__file__), 'cert.pem')
key_file = os.path.join(os.path.dirname(__file__), 'key.pem')

if os.path.exists(cert_file) and os.path.exists(key_file):
    print(f"Certificate already exists: {cert_file}")
else:
    # Use Python's ssl module to generate self-signed cert
    try:
        from OpenSSL import crypto
        # Create key pair
        k = crypto.PKey()
        k.generate_key(crypto.TYPE_RSA, 2048)
        # Create self-signed cert
        cert = crypto.X509()
        cert.get_subject().CN = "Hostel Attendance App"
        cert.set_serial_number(1000)
        cert.gmtime_adj_notBefore(0)
        cert.gmtime_adj_notAfter(365 * 24 * 60 * 60)  # 1 year
        cert.set_issuer(cert.get_subject())
        cert.set_pubkey(k)
        cert.sign(k, 'sha256')
        with open(cert_file, 'wb') as f:
            f.write(crypto.dump_certificate(crypto.FILETYPE_PEM, cert))
        with open(key_file, 'wb') as f:
            f.write(crypto.dump_privatekey(crypto.FILETYPE_PEM, k))
        print(f"Certificate generated: {cert_file}")
    except ImportError:
        # Fallback: use openssl command
        print("pyOpenSSL not available, trying openssl command...")
        subprocess.run([
            'openssl', 'req', '-x509', '-newkey', 'rsa:2048',
            '-keyout', key_file,
            '-out', cert_file,
            '-days', '365',
            '-nodes',
            '-subj', '/CN=HostelAttendanceApp'
        ], check=True)
        print(f"Certificate generated via openssl: {cert_file}")
