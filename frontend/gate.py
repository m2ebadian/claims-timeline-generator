# Password gate for the deployed app (issue #12). APP_PASSWORD set: the UI asks for it once per
# browser session before showing anything. Unset: no gate (local use). The API has its own
# API_TOKEN check (backend/api.py), so the API can't be used around the UI either.

import hmac
import os


def required_password() -> str | None:
    return os.getenv("APP_PASSWORD") or None


def password_matches(entered: str | None, expected: str) -> bool:
    # compare_digest: the time taken doesn't reveal how much of the password was right
    return entered is not None and hmac.compare_digest(entered.encode(), expected.encode())


def render_gate(st) -> bool:
    """True when the app may be shown. Pass the streamlit module (tests pass a fake)."""
    expected = required_password()
    if expected is None or st.session_state.get("unlocked"):
        return True
    st.title("Claims timeline generator")
    with st.form("password_form"):
        entered = st.text_input("Password", type="password")
        if st.form_submit_button("Open", type="primary"):
            if password_matches(entered, expected):
                st.session_state["unlocked"] = True
                st.rerun()
            st.error("Wrong password.")
    return False
