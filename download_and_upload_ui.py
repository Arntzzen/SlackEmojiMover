#!/usr/bin/env python3
"""
Download all emoji files from an exported `emoji_list.json` and optionally
automate the Slack web UI to upload them using Selenium.

Usage:
  python download_and_upload_ui.py emoji_list.json --download-dir downloaded_emoji
  python download_and_upload_ui.py emoji_list.json --download-dir downloaded_emoji --upload --workspace yourworkspace

Notes:
- The script uses Selenium + webdriver-manager to manage ChromeDriver automatically.
- For uploads it navigates to https://<workspace>.slack.com/customize/emoji and
  automates the "Add Custom Emoji" flow. You must be logged in to the workspace
  in the browser profile used by Selenium, or pass `--profile` to reuse an existing
  Chrome profile that is already logged in.
- Uploading via web UI is brittle (Slack UI changes). If you have a user token
  with emoji:add permission, using the `upload_from_json.py` API-based approach
  is more reliable.
"""

import argparse
import json
import os
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

# Selenium imports
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException, ElementClickInterceptedException
from webdriver_manager.chrome import ChromeDriverManager
from selenium.webdriver.chrome.service import Service


def download_all(json_file: str, out_dir: str):
    p = Path(out_dir)
    p.mkdir(parents=True, exist_ok=True)

    with open(json_file, 'r', encoding='utf-8') as f:
        data = json.load(f)

    emoji = data.get('emoji', {})
    if not emoji:
        print('No emoji entries found in JSON.')
        return

    for name, url in emoji.items():
        if isinstance(url, str) and url.startswith('alias:'):
            print(f'Skipping alias: {name} -> {url}')
            continue
        if not isinstance(url, str):
            print(f'Skipping unknown entry for {name}: {url}')
            continue

        # Determine file extension
        parsed = urlparse(url)
        suffix = Path(parsed.path).suffix
        if not suffix:
            suffix = '.png'
        filename = f"{name}{suffix}"
        out_path = p / filename
        if out_path.exists():
            print(f'Skipping existing file {filename}')
            continue

        try:
            print(f'Downloading {name} from {url} -> {out_path.name}')
            with requests.get(url, stream=True, timeout=30) as r:
                r.raise_for_status()
                with open(out_path, 'wb') as fh:
                    for chunk in r.iter_content(chunk_size=8192):
                        if chunk:
                            fh.write(chunk)
            time.sleep(0.1)
        except Exception as exc:
            print(f'Failed to download {url}: {exc}')

    print('Download complete.')


class SlackUploaderUI:
    def __init__(self, workspace: str, profile_path: str | None = None, headless: bool = False, slow: float = 0.5):
        self.workspace = workspace
        options = webdriver.ChromeOptions()
        if profile_path:
            # Reuse existing Chrome user profile (so you're already logged in)
            options.add_argument(f"--user-data-dir={profile_path}")
        if headless:
            options.add_argument('--headless=new')
            options.add_argument('--disable-gpu')
        # recommended for webdriver_manager-managed Chrome
        options.add_argument('--no-sandbox')
        options.add_argument('--disable-dev-shm-usage')

        service = Service(ChromeDriverManager().install())
        self.driver = webdriver.Chrome(service=service, options=options)
        self.wait = WebDriverWait(self.driver, 20)
        self.slow = slow

    def open_custom_emoji_page(self):
        url = f"https://{self.workspace}.slack.com/customize/emoji"
        print('Opening', url)
        self.driver.get(url)

        # Wait for the page to load; if not logged in, Slack will redirect to sign-in.
        try:
            # The customize page contains a file input somewhere in the DOM when ready
            self.wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, 'input[type=file], input[type="file"]')))
            print('Customize emoji page loaded.')
        except TimeoutException:
            print('Customize page did not reveal file input within timeout. You may need to login manually.')
            print('Please log in in the opened browser window, then press Enter here to continue...')
            input()

    def click_add_custom_emoji(self):
        # Try to click the "Add Custom Emoji" button which opens the modal
        try:
            # many Slack UIs use a button with text "Add Custom Emoji"
            btn = self.wait.until(EC.element_to_be_clickable((By.XPATH, "//button[contains(., 'Add Custom Emoji') or contains(., 'Add an emoji')]")))
            btn.click()
            time.sleep(self.slow)
            return True
        except Exception:
            # If not found, perhaps the page already shows the upload form.
            return False

    def upload_one(self, file_path: str, name: str):
        # Ensure modal/form is present
        try:
            # Locate file input
            file_input = self.wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, 'input[type=file]')))
        except TimeoutException:
            print('Could not find file input on page; ensure you are on the customize emoji page and logged in.')
            return False

        # Some inputs might be hidden; send_keys still works
        try:
            print(f'Uploading {file_path} as :{name}:')
            file_input.send_keys(str(file_path))
            time.sleep(self.slow)
        except Exception as exc:
            print('Failed to set file input:', exc)
            return False

        # Let Slack auto-fill the name field based on the uploaded file; do not type it manually
        # (typing caused duplicate names previously)
        time.sleep(self.slow)

        # Click Save button in modal
        try:
            save_btn = None
            # try common button texts
            candidates = ["//button[contains(., 'Save')]", "//button[contains(., 'Add Emoji')]"]
            for xp in candidates:
                try:
                    el = self.driver.find_element(By.XPATH, xp)
                    if el.is_displayed() and el.is_enabled():
                        save_btn = el
                        break
                except Exception:
                    continue

            if save_btn is None:
                # try any submit button in modal
                try:
                    save_btn = self.driver.find_element(By.XPATH, "//div[contains(@class,'c-dialog')]//button[@type='submit']")
                except Exception:
                    pass

            if save_btn is None:
                print('Could not find Save button; you may need to click Save manually.')
                return False

            # Click and wait a short while
            save_btn.click()
            time.sleep(self.slow + 0.5)

            # Optionally wait for success toast or absence of modal
            time.sleep(1.0)
            print('Upload attempted for', name)
            return True
        except ElementClickInterceptedException:
            print('Click intercepted; maybe a dialog or confirmation is blocking the button. Try again manually.')
            return False
        except Exception as exc:
            print('Failed to click Save:', exc)
            return False

    def close(self):
        try:
            self.driver.quit()
        except Exception:
            pass


def main():
    parser = argparse.ArgumentParser(description='Download emoji and optionally upload via Slack web UI')
    parser.add_argument('json_file')
    parser.add_argument('--download-dir', default='downloaded_emoji')
    parser.add_argument('--download-only', action='store_true')
    parser.add_argument('--upload', action='store_true')
    parser.add_argument('--workspace', help='Slack workspace subdomain (e.g. myteam for myteam.slack.com)')
    parser.add_argument('--profile', help='Path to Chrome user-data-dir to reuse session (optional)')
    parser.add_argument('--headless', action='store_true')
    args = parser.parse_args()

    download_all(args.json_file, args.download_dir)

    if args.download_only:
        return

    if args.upload:
        if not args.workspace:
            raise SystemExit('When --upload is used you must pass --workspace <subdomain>')

        uploader = SlackUploaderUI(args.workspace, profile_path=args.profile, headless=args.headless)
        try:
            uploader.open_custom_emoji_page()

            # iterate files in download dir in JSON order
            with open(args.json_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            emoji = data.get('emoji', {})

            for name, url in emoji.items():
                if isinstance(url, str) and url.startswith('alias:'):
                    print(f'Skipping alias {name} -> {url}')
                    continue
                # find local file
                parsed = urlparse(url)
                suffix = Path(parsed.path).suffix
                local = Path(args.download_dir) / f"{name}{suffix}"
                if not local.exists():
                    print(f'Local file for {name} not found at {local}; attempting to upload via remote URL')
                    # attempt to upload by giving the remote URL (some Slack uploads accept image_url param via web UI? unlikely)
                    # fallback: skip
                    print(f'Skipping {name} because local file missing')
                    continue

                # Click add button to ensure modal is open
                uploader.click_add_custom_emoji()
                success = uploader.upload_one(str(local.resolve()), name)
                if not success:
                    print(f'Upload failed for {name}; continuing to next')
                # small delay between uploads
                time.sleep(0.5)

        finally:
            print('Done uploading; closing browser')
            uploader.close()


if __name__ == '__main__':
    main()
