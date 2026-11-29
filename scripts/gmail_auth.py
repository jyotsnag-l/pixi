"""Run this ONCE on your laptop to let Pixi read your Gmail (read-only).

Before running:   pip install google-auth-oauthlib
Then:             python scripts/gmail_auth.py client_secret.json

It opens your browser. Sign in with your Gmail account and allow the read-only permission.
It then prints three values. Put them in Render's Environment tab (never in GitHub):
    GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET, GMAIL_REFRESH_TOKEN
"""
import sys

try:
    from google_auth_oauthlib.flow import InstalledAppFlow
except ImportError:
    raise SystemExit("First run:  pip install google-auth-oauthlib")

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]  # read-only: can't send or delete


def main():
    secrets_file = sys.argv[1] if len(sys.argv) > 1 else "client_secret.json"
    flow = InstalledAppFlow.from_client_secrets_file(secrets_file, SCOPES)
    # offline + consent make Google hand back a long-lived refresh token every time
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    if not creds.refresh_token:
        raise SystemExit(
            "Google did not return a refresh token. Remove Pixi at "
            "https://myaccount.google.com/permissions and run this again."
        )
    print("\nSuccess. Add these three values on Render (Environment tab).")
    print("Treat them like passwords: don't paste them in chat or commit them.\n")
    print(f"GMAIL_CLIENT_ID={creds.client_id}")
    print(f"GMAIL_CLIENT_SECRET={creds.client_secret}")
    print(f"GMAIL_REFRESH_TOKEN={creds.refresh_token}")


if __name__ == "__main__":
    main()