"""Emails for support cases. Every email to the ACCOUNT address ends with a clear "not you? cancel" link."""

from html import escape

from app.core.config import settings
from app.modules.notifications.services import email_service


def origin() -> str:
    return settings.public_origin.rstrip("/")


def cancel_link(token: str) -> str:
    return f"{origin()}/support#cancel={token}"


def location_link(token: str) -> str:
    return f"{origin()}/support/location#t={token}"


def mask_email(email: str | None) -> str:
    """s***i@gmail.com — enough to recognise your own address, not enough to learn someone else's."""
    if not email or "@" not in email:
        return ""
    local, domain = email.split("@", 1)
    shown = f"{local[0]}***{local[-1]}" if len(local) > 2 else f"{local[0]}***"
    return f"{shown}@{domain}"


def _send(to: str, subject: str, paragraphs: list[str], *, button: tuple[str, str] | None = None,
          cancel: str | None = None) -> None:
    text_parts = list(paragraphs)
    html_parts = [f'<p style="margin:0 0 12px;color:#4b5567;font-size:15px;line-height:1.5">{escape(p)}</p>'
                  for p in paragraphs]
    if button:
        label, url = button
        text_parts.append(f"{label}: {url}")
        html_parts.append(
            f'<p style="margin:18px 0"><a href="{escape(url, quote=True)}" style="display:inline-block;background:#4f46e5;'
            f'color:#ffffff;text-decoration:none;font-weight:600;padding:12px 18px;border-radius:10px">{escape(label)}</a></p>')
    if cancel:
        text_parts.append(f"NOT YOU? Cancel this support case now: {cancel}\n"
                          "Cancelling stops everything: support can't act on your devices for this case.")
        html_parts.append(
            '<div style="margin:18px 0 0;padding:14px 16px;border-radius:12px;background:#fef2f2;color:#991b1b;font-size:14px;line-height:1.5">'
            '<strong>Not you?</strong> Someone may be trying to get help with your devices. '
            f'<a href="{escape(cancel, quote=True)}" style="color:#991b1b;font-weight:700">Cancel this support case</a>. '
            "Cancelling stops everything: support can't act on your devices for this case.</div>")
    text = "\n\n".join(text_parts) + "\n\n— ForYou support"
    html = f"""<!doctype html><html><body style="margin:0;background:#f6f7fb;font-family:Inter,Segoe UI,Arial,sans-serif;color:#0f172a">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:32px 16px">
<table role="presentation" width="100%" style="max-width:520px;background:#ffffff;border:1px solid #e4e6ee;border-radius:16px">
<tr><td style="padding:28px 28px 8px"><div style="font-size:20px;font-weight:700;letter-spacing:-0.02em">For<span style="color:#7c3aed">You</span></div></td></tr>
<tr><td style="padding:8px 28px 28px"><h1 style="margin:0 0 12px;font-size:20px">{escape(subject)}</h1>{''.join(html_parts)}</td></tr>
</table></td></tr></table></body></html>"""
    email_service.send(to, subject, text, html)


def case_opened_to_account(to: str, ref: str, contact_email: str, cancel: str) -> None:
    _send(to, "A lost-phone support case was opened for your account", [
        f"Someone opened a lost or stolen phone support case for your ForYou account (case {ref}). "
        f"The contact email given for the case is {mask_email(contact_email)}.",
        "If this was you: we've sent a 6-digit code to this address in a separate email. Enter it on the "
        "support page together with your case reference to confirm the case.",
        "Support never signs anyone in to your account and never changes your password. Nothing happens to your "
        "devices until the case is verified with this code, your account details and a police complaint (FIR) number.",
    ], cancel=cancel)


def case_received_to_contact(to: str, ref: str) -> None:
    _send(to, f"We received your lost-phone support case {ref}", [
        f"Your case reference is {ref}. Keep it: you'll need it on the support page.",
        "If the account details you gave match a ForYou account, we've emailed a 6-digit code to that account's email "
        "address. Enter it on the support page to confirm that you own the account. Support then checks your account "
        "details and your police complaint (FIR) number.",
        "After verification, for 24 hours, support can send a private live-location link to this email address, and "
        "turn on Lost mode, ring the phone, or erase ForYou from it. Support can't switch a phone off.",
        "To block the phone on all Indian mobile networks, report it on Sanchar Saathi (CEIR) at sancharsaathi.gov.in "
        "with the phone's IMEI and your FIR.",
        "If you didn't open this case, you can ignore this email.",
    ])


def case_verified_to_account(to: str, ref: str, cancel: str) -> None:
    _send(to, "Your lost-phone support case was verified", [
        f"Support case {ref} for your ForYou account was verified. For the next 24 hours support can help with the "
        "one device named in the case: send its live location to the case's contact email, turn on Lost mode, ring it, "
        "or erase ForYou from it.",
    ], cancel=cancel)


def action_to_account(to: str, ref: str, what: str, cancel: str) -> None:
    _send(to, f"Support case {ref}: {what}", [
        f"As part of lost-phone support case {ref} for your ForYou account: {what}.",
    ], cancel=cancel)


def location_link_to_contact(to: str, ref: str, device_name: str, url: str) -> None:
    _send(to, f"Live location of {device_name} (case {ref})", [
        f"Here is a private link to the live location of {device_name}. It works for 24 hours and updates by itself while "
        "the phone is on and connected. Don't forward it: anyone with the link can see the location.",
        "If the phone has been stolen, don't try to recover it yourself. Share the location with the police "
        "handling your FIR.",
    ], button=("Open live location", url))
