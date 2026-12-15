"""Open setlistr.streamlit.app in a headless browser and wake it up if Streamlit put it to sleep.

Streamlit Community Cloud sleeps free apps after about 12 hours with no visitors and shows a
"Yes, get this app back up!" button instead. The keep-awake GitHub Action runs this every
hours so a real browser session keeps the app warm (a plain HTTP request doesn't count as a
visit, because the app only starts once the page opens its websocket).

    pip install playwright && python -m playwright install --with-deps chromium
    python scripts/keep_awake.py                         # setlistr.streamlit.app
    python scripts/keep_awake.py --url https://...       # another app

Exits non-zero if the app still isn't up at the end, so the Action shows a red X.
"""
import argparse
import sys

from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

DEFAULT_URL = "https://setlistr.streamlit.app/"
WAKE_BUTTON = "Yes, get this app back up"
PAGE_LOAD_MS = 60_000
WAKE_WAIT_MS = 240_000  # a cold start reinstalls requirements, which can take a few minutes
APP_READY_MS = 180_000


APP_SELECTOR = "[data-testid='stAppViewContainer']"


def _wait_for_app(page, timeout_ms: int) -> bool:
    """On *.streamlit.app the app renders inside an iframe, so check every frame until one shows it."""
    waited = 0
    while waited < timeout_ms:
        for frame in page.frames:
            try:
                if frame.query_selector(APP_SELECTOR):
                    print(f"App rendered in {frame.url}")
                    return True
            except Exception:  # frame navigated away mid-check
                pass
        page.wait_for_timeout(2_000)
        waited += 2_000
    return False


def keep_awake(url: str) -> bool:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=PAGE_LOAD_MS)

        button = page.get_by_role("button", name=WAKE_BUTTON)
        try:
            button.wait_for(state="visible", timeout=15_000)
            asleep = True
        except PlaywrightTimeout:
            asleep = False

        if asleep:
            print("App was asleep. Clicking the wake-up button.")
            button.click()
            try:
                button.wait_for(state="detached", timeout=WAKE_WAIT_MS)
            except PlaywrightTimeout:
                print("Wake-up button is still showing after 4 minutes.")
                browser.close()
                return False
            page.wait_for_load_state("domcontentloaded", timeout=PAGE_LOAD_MS)
        else:
            print("App was already awake.")

        # Wait for Streamlit to render the app, so the visit counts and the app finishes booting.
        if not _wait_for_app(page, APP_READY_MS):
            print("The app page never finished loading.")
            browser.close()
            return False

        page.wait_for_timeout(10_000)  # keep the session open briefly, like a real visit
        print("App is up.")
        browser.close()
        return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=DEFAULT_URL)
    args = parser.parse_args()
    return 0 if keep_awake(args.url) else 1


if __name__ == "__main__":
    sys.exit(main())
