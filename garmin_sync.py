#!/usr/bin/env python3
"""
Garmin Connect OAuth1/OAuth2 Token Manager & .FIT Activity Uploader
===================================================================
Supports:
  1. Built-in zero-extra-dependency Garmin SSO + OAuth1/OAuth2 client using
     system `requests` + `oauthlib.oauth1` (identical flow to `garth`).
  2. Optional `garth` integration if installed in the environment.
  3. Persistent OAuth1 & OAuth2 token storage in:
       ~/.config/anything_to_garmin/tokens/
     so you only need to log in once (OAuth1 token lasts ~1 year and
     auto-refreshes OAuth2 bearer tokens transparently before each upload).
"""

from __future__ import annotations

import getpass
import json
import os
import re
import time
from dataclasses import dataclass
from typing import Callable, Dict, Optional, Tuple
from urllib.parse import parse_qs

import requests
from oauthlib.oauth1 import Client as OAuth1Client

DEFAULT_TOKEN_DIR = os.path.expanduser("~/.config/anything_to_garmin/tokens")
FALLBACK_GARTH_DIR = os.path.expanduser("~/.garth")

OAUTH_CONSUMER_URL = "https://thegarth.s3.amazonaws.com/oauth_consumer.json"
# Fallback consumer credentials used by Garmin Connect Mobile (same as garth fallback)
DEFAULT_CONSUMER_KEY = "fc3e99d2-118c-44b8-8ae3-03370dde24c0"
DEFAULT_CONSUMER_SECRET = "E08WAR897WEy2knn7aFBrvegVAf0AFdWBBF"

USER_AGENT_MOBILE = "com.garmin.android.apps.connectmobile"
USER_AGENT_BROWSER = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


# Garmin's watch history only lists activities whose FIT device serial differs
# from the watch's own unit ID (verified: MyWhoosh app uses this ID). Stamping
# the real serial makes the watch ignore the activity (it shows in Connect only).
UPLOAD_DEVICE_SERIAL = 3443663310


@dataclass
class GarminUploadResult:
    success: bool
    message: str
    activity_id: Optional[str] = None


@dataclass
class GarminDeviceProfile:
    display_name: str = "Venu 4 - 45mm"
    product_id: int = 4643
    serial_number: int = UPLOAD_DEVICE_SERIAL
    software_version: int = 1832
    part_number: str = "006-B4643-00"


class GarminSyncClient:
    """Manages Garmin Connect OAuth tokens and uploads .fit files."""

    def __init__(self, token_dir: str = DEFAULT_TOKEN_DIR):
        self.token_dir = os.path.expanduser(token_dir)
        self.domain = "garmin.com"
        self.oauth1: Optional[Dict[str, str]] = None
        self.oauth2: Optional[Dict[str, object]] = None
        self.device_profile: GarminDeviceProfile = GarminDeviceProfile()
        self._load_tokens()
        self._load_cached_device_profile()

    @property
    def is_authenticated(self) -> bool:
        return bool(self.oauth1 and "oauth_token" in self.oauth1 and "oauth_token_secret" in self.oauth1)

    def get_status_label(self) -> str:
        if not self.is_authenticated:
            return "Not Logged In (Press [l] or run --garmin-login)"
        email_hint = self.oauth1.get("user_email", "Saved Token") if self.oauth1 else "Saved Token"
        dev_str = f" • {self.device_profile.display_name}" if self.device_profile.display_name else ""
        return f"Ready ({email_hint}{dev_str})"

    def _load_tokens(self):
        for candidate_dir in (self.token_dir, FALLBACK_GARTH_DIR):
            o1_path = os.path.join(candidate_dir, "oauth1_token.json")
            o2_path = os.path.join(candidate_dir, "oauth2_token.json")
            if os.path.isfile(o1_path):
                try:
                    with open(o1_path, "r", encoding="utf-8") as f:
                        self.oauth1 = json.load(f)
                    if self.oauth1 and "domain" in self.oauth1 and self.oauth1["domain"]:
                        self.domain = str(self.oauth1["domain"])
                    if os.path.isfile(o2_path):
                        with open(o2_path, "r", encoding="utf-8") as f:
                            self.oauth2 = json.load(f)
                    return
                except Exception:
                    pass

    def _save_tokens(self):
        os.makedirs(self.token_dir, exist_ok=True)
        o1_path = os.path.join(self.token_dir, "oauth1_token.json")
        o2_path = os.path.join(self.token_dir, "oauth2_token.json")
        if self.oauth1:
            with open(o1_path, "w", encoding="utf-8") as f:
                json.dump(self.oauth1, f, indent=2)
            os.chmod(o1_path, 0o600)
        if self.oauth2:
            with open(o2_path, "w", encoding="utf-8") as f:
                json.dump(self.oauth2, f, indent=2)
            os.chmod(o2_path, 0o600)

    def _load_cached_device_profile(self):
        prof_path = os.path.join(self.token_dir, "device_profile.json")
        if os.path.isfile(prof_path):
            try:
                with open(prof_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self.device_profile = GarminDeviceProfile(
                    display_name=str(data.get("display_name", "Venu 4 - 45mm")),
                    product_id=int(data.get("product_id", 4606)),
                    serial_number=UPLOAD_DEVICE_SERIAL,
                    software_version=int(data.get("software_version", 1000)),
                    part_number=str(data.get("part_number", "")),
                )
            except Exception:
                pass

    def _save_cached_device_profile(self):
        os.makedirs(self.token_dir, exist_ok=True)
        prof_path = os.path.join(self.token_dir, "device_profile.json")
        with open(prof_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "display_name": self.device_profile.display_name,
                    "product_id": self.device_profile.product_id,
                    "serial_number": self.device_profile.serial_number,
                    "software_version": self.device_profile.software_version,
                    "part_number": self.device_profile.part_number,
                },
                f,
                indent=2,
            )

    def resolve_garmin_watch_profile(
        self, preferred_query: str = "VENU", force_refresh: bool = False
    ) -> GarminDeviceProfile:
        """
        Queries the user's Garmin Connect registered devices to discover the exact
        FIT product_id (from 006-BXXXX-00 partNumber), unitId/serial_number, and
        firmware version of their watch (e.g. 'Venu 4 - 45mm').
        """
        if not self.is_authenticated:
            return self.device_profile
        if self.device_profile.part_number and not force_refresh:
            return self.device_profile

        try:
            access_token = self._ensure_valid_oauth2_access_token()
            headers = {
                "Authorization": f"Bearer {access_token}",
                "User-Agent": USER_AGENT_MOBILE,
                "NK": "NT",
            }
            endpoints = (
                f"https://connectapi.{self.domain}/device-service/deviceservice/user-devices",
                f"https://connectapi.{self.domain}/device-service/deviceregistration/devices",
            )
            candidates = []
            for url in endpoints:
                try:
                    r = requests.get(url, headers=headers, timeout=12)
                    if r.ok and isinstance(r.json(), list):
                        candidates.extend(r.json())
                except Exception:
                    pass

            query_up = preferred_query.strip().upper()
            chosen = None
            for dev in candidates:
                if not isinstance(dev, dict):
                    continue
                disp = str(
                    dev.get("productDisplayName")
                    or dev.get("displayName")
                    or dev.get("deviceTypeSimpleName")
                    or ""
                )
                if query_up and query_up in disp.upper():
                    chosen = dev
                    break
                if "VENU" in disp.upper() and chosen is None:
                    chosen = dev

            if chosen is None and candidates:
                chosen = candidates[0] if isinstance(candidates[0], dict) else None

            if chosen:
                chosen_json_str = json.dumps(chosen)
                disp = str(
                    chosen.get("productDisplayName")
                    or chosen.get("displayName")
                    or chosen.get("deviceTypeSimpleName")
                    or "Venu 4 - 45mm"
                )
                part_num = str(chosen.get("partNumber") or "")
                prod_id = self.device_profile.product_id
                m_part = re.search(r"006-B([0-9A-Fa-f]{4})-", part_num or chosen_json_str)
                if m_part:
                    raw_code = m_part.group(1)
                    prod_id = int(raw_code, 10) if raw_code.isdigit() else int(raw_code, 16)
                    if not part_num:
                        part_num = f"006-B{raw_code}-00"

                serial_val = (
                    chosen.get("unitId")
                    or chosen.get("serialNumber")
                    or chosen.get("deviceId")
                    or 12345678
                )
                try:
                    serial_int = int(str(serial_val)) & 0xFFFFFFFF
                except ValueError:
                    serial_int = 12345678

                sw_ver = 1000
                fw_str = str(
                    chosen.get("currentFirmwareVersion")
                    or chosen.get("firmwareVersion")
                    or ""
                )
                m_fw = re.search(r"(\d+)\.(\d+)", fw_str)
                if m_fw:
                    sw_ver = int(m_fw.group(1)) * 100 + int(m_fw.group(2))
                elif chosen.get("currentFirmwareVersionMajor") is not None:
                    maj = int(chosen.get("currentFirmwareVersionMajor", 10))
                    mn = int(chosen.get("currentFirmwareVersionMinor", 0))
                    sw_ver = maj * 100 + mn

                self.device_profile = GarminDeviceProfile(
                    display_name=disp,
                    product_id=prod_id,
                    serial_number=UPLOAD_DEVICE_SERIAL,
                    software_version=sw_ver,
                    part_number=part_num or f"006-B{prod_id:04d}-00",
                )
                self._save_cached_device_profile()
        except Exception:
            pass

        return self.device_profile

    def _get_consumer_credentials(self) -> Tuple[str, str]:
        try:
            resp = requests.get(OAUTH_CONSUMER_URL, timeout=10)
            if resp.ok:
                data = resp.json()
                return str(data["consumer_key"]), str(data["consumer_secret"])
        except Exception:
            pass
        return DEFAULT_CONSUMER_KEY, DEFAULT_CONSUMER_SECRET

    def login(
        self,
        email: str,
        password: str,
        mfa_prompt_fn: Optional[Callable[[], str]] = None,
    ) -> Tuple[bool, str]:
        """
        Authenticates against Garmin SSO, exchanges the ticket for OAuth1 + OAuth2
        tokens, and persists them to ~/.config/anything_to_garmin/tokens/.
        """
        # Prefer garth if installed
        try:
            import garth  # type: ignore

            garth.login(email, password, prompt_mfa=mfa_prompt_fn)
            os.makedirs(self.token_dir, exist_ok=True)
            garth.save(self.token_dir)
            self._load_tokens()
            if self.oauth1 is not None:
                self.oauth1["user_email"] = email
                self._save_tokens()
            return True, f"Logged in to Garmin Connect as {email} (via garth)"
        except ImportError:
            pass
        except Exception as exc:
            return False, f"Garmin login failed: {exc}"

        # Built-in requests + oauthlib Garmin SSO flow
        try:
            consumer_key, consumer_secret = self._get_consumer_credentials()
            sso_base = f"https://sso.{self.domain}/sso"
            sso_embed = f"{sso_base}/embed"
            embed_params = {
                "id": "gauth-widget",
                "embedWidget": "true",
                "gauthHost": sso_base,
            }
            signin_params = {
                "id": "gauth-widget",
                "embedWidget": "true",
                "gauthHost": sso_embed,
                "service": sso_embed,
                "source": sso_embed,
                "redirectAfterAccountLoginUrl": sso_embed,
                "redirectAfterAccountCreationUrl": sso_embed,
            }

            sess = requests.Session()
            sess.headers.update({"User-Agent": USER_AGENT_BROWSER})

            # Step 1: Set SSO cookies
            r_embed = sess.get(sso_embed, params=embed_params, timeout=15)
            r_embed.raise_for_status()

            # Step 2: Fetch CSRF token from signin page
            r_signin_get = sess.get(
                f"{sso_base}/signin",
                params=signin_params,
                headers={"Referer": r_embed.url},
                timeout=15,
            )
            r_signin_get.raise_for_status()
            csrf_match = re.search(
                r'name="_csrf"\s+value="(.+?)"', r_signin_get.text
            )
            if not csrf_match:
                return False, "Could not find _csrf token on Garmin SSO signin page."
            csrf_token = csrf_match.group(1)

            # Step 3: Submit credentials
            r_signin_post = sess.post(
                f"{sso_base}/signin",
                params=signin_params,
                headers={"Referer": r_signin_get.url},
                data={
                    "username": email,
                    "password": password,
                    "embed": "true",
                    "_csrf": csrf_token,
                },
                timeout=20,
            )
            r_signin_post.raise_for_status()

            title_match = re.search(
                r"<title>(.+?)</title>", r_signin_post.text, re.IGNORECASE
            )
            page_title = title_match.group(1).strip() if title_match else ""

            # Step 3b: Handle MFA if required
            if "MFA" in page_title.upper() or "verifyMFA" in r_signin_post.url:
                if mfa_prompt_fn is None:
                    return False, "Garmin MFA required — run with --garmin-login in terminal."
                mfa_code = mfa_prompt_fn().strip()
                csrf_mfa = re.search(
                    r'name="_csrf"\s+value="(.+?)"', r_signin_post.text
                )
                mfa_csrf_val = csrf_mfa.group(1) if csrf_mfa else csrf_token
                r_signin_post = sess.post(
                    f"{sso_base}/verifyMFA/loginEnterMfaCode",
                    params=signin_params,
                    headers={"Referer": r_signin_post.url},
                    data={
                        "mfa-code": mfa_code,
                        "embed": "true",
                        "_csrf": mfa_csrf_val,
                        "fromPage": "setupEnterMfaCode",
                    },
                    timeout=20,
                )
                r_signin_post.raise_for_status()
                title_match = re.search(
                    r"<title>(.+?)</title>", r_signin_post.text, re.IGNORECASE
                )
                page_title = title_match.group(1).strip() if title_match else ""

            ticket_match = re.search(r'embed\?ticket=([^"]+)"', r_signin_post.text)
            if not ticket_match:
                return (
                    False,
                    f"Garmin SSO login did not return a ticket (page title: {page_title or 'Unknown'}). Check email/password.",
                )
            ticket = ticket_match.group(1)

            # Step 4: Exchange ticket for OAuth1 token
            oauth1_client = OAuth1Client(consumer_key, client_secret=consumer_secret)
            preauth_base = f"https://connectapi.{self.domain}/oauth-service/oauth/preauthorized"
            preauth_url = (
                f"{preauth_base}?ticket={ticket}"
                f"&login-url=https://sso.{self.domain}/sso/embed&accepts-mfa-tokens=true"
            )
            uri, headers, _ = oauth1_client.sign(preauth_url, http_method="GET")
            headers["User-Agent"] = USER_AGENT_MOBILE
            r_o1 = sess.get(uri, headers=headers, timeout=15)
            r_o1.raise_for_status()
            parsed_o1 = {k: v[0] for k, v in parse_qs(r_o1.text).items()}
            if "oauth_token" not in parsed_o1 or "oauth_token_secret" not in parsed_o1:
                return False, "Failed to parse OAuth1 token from Garmin Connect."

            self.oauth1 = {
                "oauth_token": parsed_o1["oauth_token"],
                "oauth_token_secret": parsed_o1["oauth_token_secret"],
                "mfa_token": parsed_o1.get("mfa_token", ""),
                "domain": self.domain,
                "user_email": email,
            }

            # Step 5: Exchange OAuth1 for OAuth2 token
            self._refresh_oauth2(consumer_key, consumer_secret)
            self._save_tokens()
            return True, f"Logged in to Garmin Connect as {email} and saved token."
        except Exception as exc:
            return False, f"Garmin SSO login error: {exc}"

    def _refresh_oauth2(
        self,
        consumer_key: Optional[str] = None,
        consumer_secret: Optional[str] = None,
    ):
        if not self.oauth1:
            raise RuntimeError("No OAuth1 token available to refresh OAuth2.")
        if not consumer_key or not consumer_secret:
            consumer_key, consumer_secret = self._get_consumer_credentials()

        oauth1_client = OAuth1Client(
            consumer_key,
            client_secret=consumer_secret,
            resource_owner_key=self.oauth1["oauth_token"],
            resource_owner_secret=self.oauth1["oauth_token_secret"],
        )
        exchange_url = (
            f"https://connectapi.{self.domain}/oauth-service/oauth/exchange/user/2.0"
        )
        data = {}
        if self.oauth1.get("mfa_token"):
            data["mfa_token"] = self.oauth1["mfa_token"]

        uri, headers, body = oauth1_client.sign(
            exchange_url,
            http_method="POST",
            headers={
                "User-Agent": USER_AGENT_MOBILE,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            body=data,
        )
        resp = requests.post(uri, headers=headers, data=body, timeout=15)
        resp.raise_for_status()
        token_data = resp.json()
        now = int(time.time())
        token_data["expires_at"] = now + int(token_data.get("expires_in", 3600))
        token_data["refresh_token_expires_at"] = now + int(
            token_data.get("refresh_token_expires_in", 86400)
        )
        self.oauth2 = token_data
        self._save_tokens()

    def _ensure_valid_oauth2_access_token(self) -> str:
        if not self.is_authenticated:
            raise RuntimeError(
                "Not logged into Garmin Connect. Run with --garmin-login first."
            )
        now = int(time.time())
        if (
            not self.oauth2
            or "access_token" not in self.oauth2
            or int(self.oauth2.get("expires_at", 0)) <= now + 60
        ):
            self._refresh_oauth2()
        assert self.oauth2 is not None
        return str(self.oauth2["access_token"])

    def _set_activity_name(self, act_id: str, activity_name: str):
        """Sets the activity title on Garmin Connect (e.g. 'Virtual Walk')."""
        if not act_id or not str(act_id).isdigit():
            return
        try:
            access_token = self._ensure_valid_oauth2_access_token()
            url = f"https://connectapi.{self.domain}/activity-service/activity/{act_id}"
            headers = {
                "Authorization": f"Bearer {access_token}",
                "User-Agent": USER_AGENT_MOBILE,
                "Content-Type": "application/json",
                "NK": "NT",
            }
            requests.put(
                url,
                headers=headers,
                json={"activityId": int(act_id), "activityName": activity_name},
                timeout=10,
            )
        except Exception:
            pass

    def _find_recent_activity_id_after_upload(
        self, expected_start_unix_ts: Optional[float] = None
    ) -> Optional[str]:
        """Polls recent activities briefly after an async 202 upload to get the new activityId."""
        try:
            access_token = self._ensure_valid_oauth2_access_token()
            headers = {
                "Authorization": f"Bearer {access_token}",
                "User-Agent": USER_AGENT_MOBILE,
                "NK": "NT",
            }
            if expected_start_unix_ts is not None and expected_start_unix_ts > 0:
                d_start = time.strftime(
                    "%Y-%m-%d", time.gmtime(expected_start_unix_ts - 86400)
                )
                d_end = time.strftime(
                    "%Y-%m-%d", time.gmtime(expected_start_unix_ts + 86400)
                )
                url = (
                    f"https://connectapi.{self.domain}/activitylist-service/activities/"
                    f"search/activities?startDate={d_start}&endDate={d_end}&limit=25"
                )
            else:
                url = f"https://connectapi.{self.domain}/activitylist-service/activities/search/activities?limit=3"

            for _ in range(5):
                time.sleep(1.5)
                r = requests.get(url, headers=headers, timeout=10)
                if r.ok and isinstance(r.json(), list) and r.json():
                    items = r.json()
                    if expected_start_unix_ts is not None and expected_start_unix_ts > 0:
                        for act in items:
                            if not isinstance(act, dict) or not act.get("activityId"):
                                continue
                            # Check beginTimestamp (ms) if present
                            b_ts = act.get("beginTimestamp")
                            if b_ts is not None:
                                if abs(float(b_ts) / 1000.0 - expected_start_unix_ts) <= 300:
                                    return str(act["activityId"])
                            # Fallback: check startTimeGMT string
                            gmt_str = str(act.get("startTimeGMT") or "")
                            if gmt_str:
                                try:
                                    import calendar
                                    t_struct = time.strptime(gmt_str, "%Y-%m-%d %H:%M:%S")
                                    gmt_ts = float(calendar.timegm(t_struct))
                                    if abs(gmt_ts - expected_start_unix_ts) <= 300:
                                        return str(act["activityId"])
                                except Exception:
                                    pass
                    else:
                        top = items[0]
                        if isinstance(top, dict) and top.get("activityId"):
                            return str(top["activityId"])
        except Exception:
            pass
        return None

    def upload_fit_file(
        self,
        fit_filepath: str,
        activity_name: str = "Virtual Walk",
        expected_start_unix_ts: Optional[float] = None,
    ) -> GarminUploadResult:
        """Uploads a local .fit file to Garmin Connect and tags it as 'Virtual Walk'."""
        if not os.path.isfile(fit_filepath):
            return GarminUploadResult(
                False, f"FIT file not found: {fit_filepath}"
            )

        if not self.is_authenticated:
            return GarminUploadResult(
                False,
                "Saved locally (Not logged into Garmin — run --garmin-login or press [l])",
            )

        # Try garth first if installed
        try:
            import garth  # type: ignore

            garth.resume(self.token_dir)
            with open(fit_filepath, "rb") as f:
                res = garth.client.upload(f)
            garth.save(self.token_dir)
            act_id = None
            if isinstance(res, dict):
                statuses = (
                    res.get("detailedImportResult", {}).get("successes", [])
                )
                if statuses and isinstance(statuses[0], dict):
                    act_id = str(statuses[0].get("internalId", ""))
            if not act_id:
                act_id = self._find_recent_activity_id_after_upload(
                    expected_start_unix_ts=expected_start_unix_ts
                )
            if act_id and activity_name:
                self._set_activity_name(act_id, activity_name)
            return GarminUploadResult(
                True,
                f"Synced '{activity_name}' to Garmin Connect! ({os.path.basename(fit_filepath)})",
                activity_id=act_id,
            )
        except ImportError:
            pass
        except Exception:
            # Fall through to built-in uploader
            pass

        try:
            access_token = self._ensure_valid_oauth2_access_token()
            upload_url = f"https://connectapi.{self.domain}/upload-service/upload/.fit"
            filename = os.path.basename(fit_filepath)
            with open(fit_filepath, "rb") as f:
                files = {"file": (filename, f, "application/octet-stream")}
                headers = {
                    "Authorization": f"Bearer {access_token}",
                    "User-Agent": USER_AGENT_MOBILE,
                    "NK": "NT",
                }
                resp = requests.post(
                    upload_url, headers=headers, files=files, timeout=30
                )

            if resp.status_code in (200, 201, 202):
                act_id = None
                try:
                    payload = resp.json()
                    successes = payload.get("detailedImportResult", {}).get(
                        "successes", []
                    )
                    if successes:
                        act_id = str(successes[0].get("internalId", ""))
                except Exception:
                    pass
                if not act_id:
                    act_id = self._find_recent_activity_id_after_upload(
                        expected_start_unix_ts=expected_start_unix_ts
                    )
                if act_id and activity_name:
                    self._set_activity_name(act_id, activity_name)
                id_suffix = f" [ID: {act_id}]" if act_id else ""
                return GarminUploadResult(
                    True,
                    f"Synced '{activity_name}' to Garmin Connect!{id_suffix}",
                    activity_id=act_id,
                )
            elif resp.status_code == 409:
                dup_id = None
                try:
                    failures = resp.json().get("detailedImportResult", {}).get("failures", [])
                    if failures and failures[0].get("internalId"):
                        dup_id = str(failures[0]["internalId"])
                except Exception:
                    pass
                return GarminUploadResult(
                    False,
                    f"Duplicate 409 on Garmin Connect (internalId={dup_id}).",
                    activity_id=dup_id,
                )
            else:
                return GarminUploadResult(
                    False,
                    f"Garmin upload HTTP {resp.status_code}: {resp.text[:120]}",
                )
        except Exception as exc:
            return GarminUploadResult(False, f"Garmin upload failed: {exc}")


def interactive_cli_login(token_dir: str = DEFAULT_TOKEN_DIR) -> int:
    """Interactive terminal prompt for Garmin Connect credentials + MFA."""
    print("========================================================================")
    print("  GARMIN CONNECT LOGIN (AnythingToGarmin)")
    print("========================================================================")
    print(f"  Tokens will be saved to: {os.path.expanduser(token_dir)}")
    print("------------------------------------------------------------------------")
    email = input("  Garmin Connect Email   : ").strip()
    if not email:
        print("  Aborted (empty email).")
        return 1
    password = getpass.getpass("  Garmin Connect Password: ")
    if not password:
        print("  Aborted (empty password).")
        return 1

    client = GarminSyncClient(token_dir=token_dir)
    print("  Authenticating with Garmin SSO...")
    ok, msg = client.login(
        email=email,
        password=password,
        mfa_prompt_fn=lambda: input("  Enter Garmin 2FA/MFA Code: "),
    )
    print(f"  Result: {msg}")
    return 0 if ok else 1
