import asyncio
import smtplib
from email.message import EmailMessage
from typing import Optional

from loguru import logger

from api.constants import (
    SMTP_FROM_EMAIL,
    SMTP_HOST,
    SMTP_PASSWORD,
    SMTP_PORT,
    SMTP_USER,
    UI_APP_URL,
)


def _send_email_sync(
    to_email: str,
    subject: str,
    body: str,
    html_body: Optional[str] = None,
    from_email: Optional[str] = None,
) -> None:
    """Synchronous SMTP email sender."""
    sender = from_email or SMTP_FROM_EMAIL

    if not SMTP_PASSWORD:
        raise ValueError("SMTP_PASSWORD is not configured in environment variables.")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content(body)

    if html_body:
        msg.add_alternative(html_body, subtype="html")

    logger.info(f"Sending email via {SMTP_HOST}:{SMTP_PORT} to {to_email}...")

    # Port 465 uses SSL/TLS from start; 587 uses STARTTLS
    if SMTP_PORT == 465:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=15) as server:
            server.login(SMTP_USER, SMTP_PASSWORD)
            server.send_message(msg)
    else:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as server:
            server.starttls()
            server.login(SMTP_USER, SMTP_PASSWORD)
            server.send_message(msg)

    logger.info(f"Email successfully sent to {to_email}")


async def send_email(
    to_email: str,
    subject: str,
    body: str,
    html_body: Optional[str] = None,
    from_email: Optional[str] = None,
) -> None:
    """Asynchronous wrapper to send an email using SMTP."""
    await asyncio.to_thread(
        _send_email_sync,
        to_email=to_email,
        subject=subject,
        body=body,
        html_body=html_body,
        from_email=from_email,
    )


async def send_otp_email(to_email: str, code: str, expires_minutes: int = 10) -> bool:
    """Send a sign-in / signup code. Plain text. Returns False (never raises)."""
    body = (
        f"Your 42Voice code is {code}.\n\n"
        f"It expires in {expires_minutes} minutes. If you did not ask for it, "
        "you can ignore this email.\n\n"
        "The 42Voice Team\n"
    )
    try:
        await send_email(
            to_email=to_email, subject=f"Your 42Voice code is {code}", body=body
        )
        return True
    except Exception as e:
        logger.error(f"Sign-in code email to {to_email} failed: {e}")
        return False


async def send_password_reset_email(
    to_email: str,
    reset_url: str,
    recipient_name: Optional[str] = None,
    expires_minutes: int = 30,
) -> bool:
    """Send a password reset link. Returns False (never raises) on failure."""
    display_name = (
        recipient_name.strip()
        if recipient_name and recipient_name.strip()
        else to_email.split("@")[0].title()
    )
    subject = "Reset your 42Voice password"
    plain_body = f"""Hello {display_name},

We received a request to reset your 42Voice password.

Open this link to choose a new password (valid for {expires_minutes} minutes):
{reset_url}

If you did not ask for this, you can ignore this email. Your password will not change.

The 42Voice Team
"""
    html_body = f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:0;background-color:#f4f4f5;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#18181b;">
  <table width="100%" border="0" cellspacing="0" cellpadding="0" style="padding:32px 16px;">
    <tr><td align="center">
      <table width="100%" border="0" cellspacing="0" cellpadding="0" style="max-width:560px;background:#ffffff;border-radius:8px;border:1px solid #e4e4e7;overflow:hidden;">
        <tr><td style="background:#09090b;padding:24px 32px;">
          <span style="color:#ffffff;font-size:20px;font-weight:700;">42<span style="color:#3b82f6;">Voice</span></span>
        </td></tr>
        <tr><td style="padding:32px;">
          <h2 style="margin:0 0 16px 0;font-size:20px;font-weight:600;color:#09090b;">Hello {display_name},</h2>
          <p style="margin:0 0 20px 0;font-size:14px;line-height:22px;color:#52525b;">
            We received a request to reset your password. Click the button below to choose a new one.
            This link is valid for {expires_minutes} minutes.
          </p>
          <p style="margin:28px 0;text-align:center;">
            <a href="{reset_url}" style="display:inline-block;background:#09090b;color:#ffffff;text-decoration:none;font-size:14px;font-weight:600;padding:12px 28px;border-radius:6px;">Reset password</a>
          </p>
          <p style="margin:0;font-size:12px;line-height:18px;color:#94a3b8;">
            If you did not ask for this, ignore this email. Your password will not change.
          </p>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body>
</html>"""
    try:
        await send_email(
            to_email=to_email,
            subject=subject,
            body=plain_body,
            html_body=html_body,
        )
        return True
    except Exception as e:
        logger.error(f"Failed to send password reset email to {to_email}: {e}")
        return False


async def send_admin_password_change_email(
    to_email: str,
    new_password: str,
    recipient_name: Optional[str] = None,
    login_url: Optional[str] = None,
) -> bool:
    """Tell a user an administrator set a new password. Returns False (never raises) on failure."""
    portal_url = login_url or f"{UI_APP_URL.rstrip('/')}/auth/login"
    display_name = (
        recipient_name.strip()
        if recipient_name and recipient_name.strip()
        else to_email.split("@")[0].title()
    )
    subject = "Your 42Voice password was changed"
    plain_body = f"""Hello {display_name},

A 42Voice administrator has set a new password for your account.

Portal URL: {portal_url}
Email: {to_email}
New Password: {new_password}

For your security, you will be asked to choose your own password the next time you sign in.

If you were not expecting this, please contact your administrator.

The 42Voice Team
"""
    html_body = f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:0;background-color:#f4f4f5;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#18181b;">
  <table width="100%" border="0" cellspacing="0" cellpadding="0" style="padding:32px 16px;">
    <tr><td align="center">
      <table width="100%" border="0" cellspacing="0" cellpadding="0" style="max-width:560px;background:#ffffff;border-radius:8px;border:1px solid #e4e4e7;overflow:hidden;">
        <tr><td style="background:#09090b;padding:24px 32px;">
          <span style="color:#ffffff;font-size:20px;font-weight:700;">42<span style="color:#3b82f6;">Voice</span></span>
        </td></tr>
        <tr><td style="padding:32px;">
          <h2 style="margin:0 0 16px 0;font-size:20px;font-weight:600;color:#09090b;">Hello {display_name},</h2>
          <p style="margin:0 0 20px 0;font-size:14px;line-height:22px;color:#52525b;">
            A 42Voice administrator has set a new password for your account.
          </p>
          <div style="background-color:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;padding:20px;margin:24px 0;">
            <table width="100%" border="0" cellspacing="0" cellpadding="4" style="font-size:14px;">
              <tr>
                <td width="120" style="color:#64748b;font-weight:500;">Portal:</td>
                <td><a href="{portal_url}" style="color:#2563eb;text-decoration:underline;">{portal_url}</a></td>
              </tr>
              <tr>
                <td style="color:#64748b;font-weight:500;">Email:</td>
                <td style="font-weight:600;color:#0f172a;">{to_email}</td>
              </tr>
              <tr>
                <td style="color:#64748b;font-weight:500;">New password:</td>
                <td><code style="font-family:SFMono-Regular,Consolas,'Liberation Mono',Menlo,monospace;font-size:15px;font-weight:700;background-color:#e2e8f0;color:#0f172a;padding:3px 8px;border-radius:4px;letter-spacing:0.5px;">{new_password}</code></td>
              </tr>
            </table>
          </div>
          <p style="margin:28px 0;text-align:center;">
            <a href="{portal_url}" style="display:inline-block;background:#09090b;color:#ffffff;text-decoration:none;font-size:14px;font-weight:600;padding:12px 28px;border-radius:6px;">Sign in &rarr;</a>
          </p>
          <div style="background-color:#fef3c7;border:1px solid #fde68a;border-radius:6px;padding:14px;">
            <p style="margin:0;font-size:13px;line-height:18px;color:#92400e;">
              <strong>Change it after signing in:</strong> you will be asked to choose your own password the next time you sign in.
              If you were not expecting this email, please contact your administrator.
            </p>
          </div>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body>
</html>"""
    try:
        await send_email(
            to_email=to_email,
            subject=subject,
            body=plain_body,
            html_body=html_body,
        )
        return True
    except Exception as e:
        logger.error(f"Failed to send password change email to {to_email}: {e}")
        return False


async def send_welcome_credentials_email(
    to_email: str,
    temporary_password: str,
    recipient_name: Optional[str] = None,
    role_label: str = "Client",
    login_url: Optional[str] = None,
) -> bool:
    """Send login credentials with temporary password and first-login change requirement."""
    portal_url = login_url or f"{UI_APP_URL.rstrip('/')}/auth/login"
    display_name = recipient_name.strip() if recipient_name and recipient_name.strip() else to_email.split("@")[0].title()

    subject = "Welcome to 42Voice - Your Account Credentials"

    plain_body = f"""Hello {display_name},

Your account has been created on the 42Voice platform as a {role_label}.

Here are your initial login credentials:
Portal URL: {portal_url}
Email: {to_email}
Temporary Password: {temporary_password}

IMPORTANT SECURITY NOTICE:
For your security, you will be required to change your temporary password upon your first login before you can access the platform.

Best regards,
The 42Voice Team
"""

    html_body = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <title>Your 42Voice Account Credentials</title>
</head>
<body style="margin: 0; padding: 0; background-color: #f4f4f5; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; color: #18181b;">
  <table width="100%" border="0" cellspacing="0" cellpadding="0" style="background-color: #f4f4f5; padding: 32px 16px;">
    <tr>
      <td align="center">
        <table width="100%" border="0" cellspacing="0" cellpadding="0" style="max-width: 560px; background-color: #ffffff; border-radius: 8px; border: 1px solid #e4e4e7; overflow: hidden; box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.05);">
          <!-- Header -->
          <tr>
            <td style="background-color: #09090b; padding: 24px 32px; text-align: left;">
              <span style="color: #ffffff; font-size: 20px; font-weight: 700; letter-spacing: -0.5px;">42<span style="color: #3b82f6;">Voice</span></span>
            </td>
          </tr>
          <!-- Body -->
          <tr>
            <td style="padding: 32px;">
              <h2 style="margin: 0 0 16px 0; font-size: 20px; font-weight: 600; color: #09090b;">Hello {display_name},</h2>
              <p style="margin: 0 0 20px 0; font-size: 14px; line-height: 22px; color: #52525b;">
                Your account has been registered on the 42Voice AI platform with the role of <strong>{role_label}</strong>.
              </p>

              <div style="background-color: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 20px; margin: 24px 0;">
                <p style="margin: 0 0 10px 0; font-size: 12px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px; color: #64748b;">Login Credentials</p>
                <table width="100%" border="0" cellspacing="0" cellpadding="4" style="font-size: 14px;">
                  <tr>
                    <td width="140" style="color: #64748b; font-weight: 500;">Portal:</td>
                    <td><a href="{portal_url}" style="color: #2563eb; text-decoration: underline;">{portal_url}</a></td>
                  </tr>
                  <tr>
                    <td style="color: #64748b; font-weight: 500;">Email:</td>
                    <td style="font-weight: 600; color: #0f172a;">{to_email}</td>
                  </tr>
                  <tr>
                    <td style="color: #64748b; font-weight: 500;">Temporary Password:</td>
                    <td>
                      <code style="font-family: SFMono-Regular, Consolas, 'Liberation Mono', Menlo, monospace; font-size: 15px; font-weight: 700; background-color: #e2e8f0; color: #0f172a; padding: 3px 8px; border-radius: 4px; letter-spacing: 0.5px;">{temporary_password}</code>
                    </td>
                  </tr>
                </table>
              </div>

              <!-- Call to action button -->
              <table width="100%" border="0" cellspacing="0" cellpadding="0" style="margin: 28px 0 20px 0;">
                <tr>
                  <td align="center">
                    <a href="{portal_url}" style="display: inline-block; background-color: #09090b; color: #ffffff; text-decoration: none; font-size: 14px; font-weight: 600; padding: 12px 28px; border-radius: 6px;">Sign In to Your Account &rarr;</a>
                  </td>
                </tr>
              </table>

              <!-- Notice -->
              <div style="background-color: #fef3c7; border: 1px solid #fde68a; border-radius: 6px; padding: 14px; margin-top: 24px;">
                <p style="margin: 0; font-size: 13px; line-height: 18px; color: #92400e;">
                  <strong>&#9888;&#65039; Mandatory Password Change:</strong> For your security, upon signing in with this temporary password, you will be prompted to create a new private password before accessing the system.
                </p>
              </div>
            </td>
          </tr>
          <!-- Footer -->
          <tr>
            <td style="background-color: #f8fafc; border-top: 1px solid #e4e4e7; padding: 16px 32px; text-align: center; font-size: 12px; color: #94a3b8;">
              &copy; 42Voice AI Platform. All rights reserved.
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""

    try:
        await send_email(
            to_email=to_email,
            subject=subject,
            body=plain_body,
            html_body=html_body,
        )
        return True
    except Exception as e:
        logger.error(f"Failed to send welcome credentials email to {to_email}: {e}")
        return False
