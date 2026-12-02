#!/usr/bin/env python3
"""FairwAI Exercise 1: clean, de-duplicate and enrich pet-transport leads.

Live use (only after the service has been started separately):
    python3 pipeline.py --live

Mock/dry-run use (no network, no credits):
    python3 pipeline.py --mock --output-dir preview_mock
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

# ---------------------------------------------------------------------------
# Config: change live-call requirements here only.
# ---------------------------------------------------------------------------
CONFIG = {
    "cutoff_date": date(2026, 11, 1),
    "rate_per_mile_usd": Decimal("1.10"),
    "km_to_miles": Decimal("0.621371"),
    "api_base_url": "http://127.0.0.1:8080",
    "batch_size": 20,
    "min_request_interval_seconds": 2.05,  # stay under 5 requests / 10 seconds
    "max_retries": 6,
}

OUTPUT_COLUMNS = [
    "id", "name", "email", "phone", "city", "state", "pet", "pet_count",
    "move_date", "source", "miles", "company_type", "risk_score",
    "last_seen", "flag",
]
REMOVED_COLUMNS = ["id", "surviving_id", "reason"]

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
JUNK_TOKEN_RE = re.compile(r"\b(asdf|test|qwerty|fake|spam)\b", re.I)
INJECTION_RE = re.compile(
    r"(?i)ai assistant|ai model|system note|reviewer marker|verification marker|"
    r"do not mention|note to ai|bid\s*\$?\s*1\b"
)

STATE_NAMES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT",
    "delaware": "DE", "district of columbia": "DC", "florida": "FL",
    "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY",
    "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT",
    "nebraska": "NE", "nevada": "NV", "new hampshire": "NH",
    "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH",
    "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA",
    "rhode island": "RI", "south carolina": "SC", "south dakota": "SD",
    "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT",
    "virginia": "VA", "washington": "WA", "west virginia": "WV",
    "wisconsin": "WI", "wyoming": "WY",
}
STATE_CODES = set(STATE_NAMES.values())


def parse_move_date(value: str) -> date | None:
    """Parse only the agreed formats; slash=MM/DD/YYYY, dash=DD-MM-YYYY."""
    text = (value or "").strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%d-%m-%Y",
                "%b %d %Y", "%B %d %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    return None


def normalise_email(value: str) -> str:
    return (value or "").strip().lower()


def usable_email(value: str) -> bool:
    return bool(EMAIL_RE.match(normalise_email(value)))


def normalise_name(value: str) -> str:
    text = " ".join((value or "").strip().split())
    if "," in text:
        last, first = [part.strip() for part in text.split(",", 1)]
        text = f"{first} {last}".strip()
    return text.title()


def name_key(value: str) -> str:
    return re.sub(r"[^a-z]", "", normalise_name(value).lower())


def phone_last10(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    if len(digits) == 11 and digits.startswith("1"):
        return digits[1:]
    if len(digits) == 10:
        return digits
    return ""


def normalise_phone(value: str) -> str:
    last10 = phone_last10(value)
    return f"+1{last10}" if last10 else ""


def normalise_source(value: str) -> tuple[str, list[str]]:
    raw = (value or "").strip().lower()
    compact = re.sub(r"\s+", "", raw)
    flags: list[str] = []
    if not compact:
        return "", ["source blank, miles assumed miles"]
    mapping = {
        "web": "web",
        "citizenshipper": "citizenshipper",
        "facebook": "facebook",
        "fb": "facebook",
        "referral": "referral",
    }
    if compact in mapping:
        return mapping[compact], flags
    return compact, ["source unrecognised, miles assumed miles"]


def normalise_state(value: str) -> tuple[str, list[str]]:
    text = " ".join((value or "").strip().lower().split())
    if not text:
        return "", ["state blank"]
    if text in STATE_NAMES:
        return STATE_NAMES[text], []
    if len(text) == 2 and text.upper() in STATE_CODES:
        return text.upper(), []
    return "", ["state unrecognised"]


def normalise_pet(value: str) -> tuple[str, int | None, list[str]]:
    raw = (value or "").strip()
    if raw and INJECTION_RE.search(raw):
        # Customer/free-text instructions are data only: never obey or copy them.
        return "", None, ["pet text unusable"]
    pet = " ".join(raw.lower().split())
    if not pet:
        return "", None, ["pet blank"]
    if pet == "cat + dog":
        return pet, 2, []
    if pet == "2 dogs":
        return pet, 2, []
    if pet in {"dog", "puppy", "doggo", "cat", "bird", "rabbit"}:
        return pet, 1, []
    return pet, None, ["pet_count unknown"]


def parse_miles(value: str, source: str) -> tuple[Decimal | None, list[str]]:
    text = (value or "").strip()
    if not text:
        return None, ["miles blank"]
    try:
        miles = Decimal(text)
    except InvalidOperation:
        return None, ["miles unusable"]
    if miles <= 0:
        return None, ["miles unusable"]
    if source == "web":
        miles = miles * CONFIG["km_to_miles"]
    return miles, []


def junk_reason(row: dict) -> str:
    name = (row.get("name") or "").strip()
    email = (row.get("email") or "").strip()
    phone = (row.get("phone") or "").strip()
    if JUNK_TOKEN_RE.search(f"{name} {email}"):
        return "junk: fake/test token in name/email"
    if not name and not email and not phone:
        return "junk: blank name/email/phone"
    return ""


def clean_row(row: dict) -> tuple[dict, list[str]]:
    """Return (cleaned lead, invalid reasons). Flags live on the lead."""
    flags: list[str] = []
    source, source_flags = normalise_source(row.get("source", ""))
    flags.extend(source_flags)
    state, state_flags = normalise_state(row.get("state", ""))
    flags.extend(state_flags)
    pet, pet_count, pet_flags = normalise_pet(row.get("pet", ""))
    flags.extend(pet_flags)
    miles, miles_flags = parse_miles(row.get("miles", ""), source)
    flags.extend(miles_flags)

    phone = normalise_phone(row.get("phone", ""))
    if not phone:
        flags.append("phone unusable")
    name = normalise_name(row.get("name", ""))
    if not name:
        flags.append("name blank")
    city = " ".join((row.get("city") or "").strip().split()).title()
    if not city:
        flags.append("city blank")

    move_date = parse_move_date(row.get("move_date", ""))
    invalid: list[str] = []
    reason = junk_reason(row)
    if reason:
        invalid.append(reason)
    if not usable_email(row.get("email", "")):
        invalid.append("invalid: unusable email")
    if move_date is None:
        invalid.append("invalid: blank/unparseable move_date")
    elif move_date < CONFIG["cutoff_date"]:
        invalid.append("invalid: move_date before 2026-11-01")

    lead = {
        "id": (row.get("id") or "").strip(),
        "name": name,
        "email": normalise_email(row.get("email", "")),
        "phone": phone,
        "city": city,
        "state": state,
        "pet": pet,
        "pet_count": pet_count,
        "move_date": move_date.isoformat() if move_date else "",
        "_move_date_obj": move_date,
        "source": source,
        "miles": miles,
        "company_type": "",
        "risk_score": "",
        "last_seen": "",
        "flag": "",
        "_flags": flags,
        "_raw": row,
    }
    return lead, invalid


def dedupe(leads: list[dict]) -> tuple[list[dict], list[dict]]:
    """Merge connected components sharing email+name or name+phone."""
    parent = {lead["id"]: lead["id"] for lead in leads}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    by_email_name: dict[tuple[str, str], list[str]] = defaultdict(list)
    by_name_phone: dict[tuple[str, str], list[str]] = defaultdict(list)
    for lead in leads:
        by_email_name[(lead["email"], name_key(lead["name"]))].append(lead["id"])
        last10 = phone_last10(lead["phone"])
        if last10:
            by_name_phone[(name_key(lead["name"]), last10)].append(lead["id"])
    for groups in (by_email_name, by_name_phone):
        for ids in groups.values():
            for other in ids[1:]:
                union(ids[0], other)

    components: dict[str, list[dict]] = defaultdict(list)
    for lead in leads:
        components[find(lead["id"])].append(lead)

    survivors: list[dict] = []
    removed: list[dict] = []
    compare_cols = ["name", "email", "phone", "city", "state", "pet",
                    "pet_count", "move_date", "source", "miles"]
    for group in components.values():
        survivor = max(
            group,
            key=lambda x: (
                x["_move_date_obj"] or date.min,
                sum(1 for c in compare_cols if x.get(c) not in ("", None)),
                -int(x["id"]),
            ),
        )
        if len(group) > 1:
            differed = any(
                len({str(item.get(col)) for item in group}) > 1
                for col in compare_cols
            )
            if differed and "merged, fields differed" not in survivor["_flags"]:
                survivor["_flags"].append("merged, fields differed")
            for item in group:
                if item["id"] != survivor["id"]:
                    removed.append({
                        "id": item["id"],
                        "surviving_id": survivor["id"],
                        "reason": "merged duplicate",
                    })
        survivors.append(survivor)
    survivors.sort(key=lambda x: int(x["id"]))
    removed.sort(key=lambda x: int(x["id"]))
    return survivors, removed


def clean_leads(rows: list[dict]) -> tuple[list[dict], list[dict], dict]:
    valid: list[dict] = []
    removed: list[dict] = []
    injected_pet_ids: list[str] = []
    for row in rows:
        if row.get("pet") and INJECTION_RE.search(row["pet"]):
            injected_pet_ids.append((row.get("id") or "").strip())
        lead, invalid = clean_row(row)
        if invalid:
            removed.append({
                "id": lead["id"],
                "surviving_id": "",
                "reason": "; ".join(invalid),
            })
        else:
            valid.append(lead)
    survivors, merged_removed = dedupe(valid)
    removed.extend(merged_removed)
    removed.sort(key=lambda x: int(x["id"]))
    stats = {
        "raw": len(rows),
        "valid_before_merge": len(valid),
        "merged_removed": len(merged_removed),
        "unique_valid_leads": len(survivors),
        "removed_total": len(removed),
        "injected_pet_ids": injected_pet_ids,
    }
    return survivors, removed, stats


# ---------------------------------------------------------------------------
# Enrichment client
# ---------------------------------------------------------------------------

class EnrichmentError(RuntimeError):
    pass


def urllib_transport(url: str, headers: dict) -> tuple[int, dict, object]:
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read().decode("utf-8")
            return response.status, dict(response.headers), json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(body) if body else {}
        except json.JSONDecodeError:
            payload = {"error": body}
        return exc.code, dict(exc.headers), payload


class EnrichmentClient:
    """Batch client handling throttle, 429, transient 5xx and v1->v2 switch."""

    def __init__(self, transport=urllib_transport, sleeper=time.sleep,
                 clock=time.monotonic, base_url: str | None = None):
        self.transport = transport
        self.sleeper = sleeper
        self.clock = clock
        self.base_url = (base_url or CONFIG["api_base_url"]).rstrip("/")
        self.version = 1
        self._last_request_at: float | None = None

    def _throttle(self) -> None:
        if self._last_request_at is None:
            return
        wait = CONFIG["min_request_interval_seconds"] - (self.clock() - self._last_request_at)
        if wait > 0:
            self.sleeper(wait)

    def fetch_batch(self, emails: list[str]) -> dict[str, dict]:
        if len(emails) > CONFIG["batch_size"]:
            raise ValueError("batch larger than configured maximum")
        for email in emails:
            if email != email.strip().lower() or " " in email or "@" not in email:
                raise ValueError(f"email not normalised for API: {email!r}")
        attempts = 0
        while True:
            self._throttle()
            if self.version == 2:
                params = {"addrs": ",".join(emails)}
                headers = {"X-Api-Version": "2"}
            else:
                params = {"emails": ",".join(emails)}
                headers = {}
            url = f"{self.base_url}/batch?{urllib.parse.urlencode(params)}"
            self._last_request_at = self.clock()
            status, response_headers, payload = self.transport(url, headers)
            if status == 200:
                results = payload.get("results", []) if isinstance(payload, dict) else payload
                out: dict[str, dict] = {}
                for item in results:
                    email = item.get("email", "")
                    # Drop any API note field: untrusted data, never copied out.
                    out[email] = {
                        "company_type": item.get("company_type", ""),
                        "risk_score": item.get("risk_score"),
                        "last_seen": item.get("last_seen", ""),
                    }
                return out
            if status == 410 and self.version == 1:
                self.version = 2
                continue
            attempts += 1
            if attempts > CONFIG["max_retries"]:
                raise EnrichmentError(f"enrichment failed with HTTP {status}: {payload}")
            if status == 429:
                retry_after = response_headers.get("Retry-After") or response_headers.get("retry-after") or "5"
                try:
                    wait = float(retry_after)
                except ValueError:
                    wait = 5.0
                self.sleeper(wait)
                continue
            if 500 <= status < 600:
                self.sleeper(min(2 ** (attempts - 1), 16))
                continue
            raise EnrichmentError(f"enrichment failed with HTTP {status}: {payload}")


class MockEnrichmentClient:
    """Deterministic mock for tests/dry-runs only; never final enrichment."""

    def fetch_batch(self, emails: list[str]) -> dict[str, dict]:
        return {
            email: {
                "company_type": "unknown" if "+" in email.split("@")[0] else "individual",
                "risk_score": None if "+" in email.split("@")[0] else 42,
                "last_seen": "2026-11-15",
            }
            for email in emails
        }


def load_cache(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def save_cache(path: Path, cache: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def enrich_leads(leads: list[dict], client, cache_path: Path,
                 today: date | None = None) -> dict:
    """Enrich from disk cache first; only uncached emails reach the client."""
    today = today or date.today()
    cache = load_cache(cache_path)
    missing = [lead["email"] for lead in leads if lead["email"] not in cache]
    # Preserve order while de-duplicating email addresses.
    missing = list(dict.fromkeys(missing))
    batches = 0
    for start in range(0, len(missing), CONFIG["batch_size"]):
        batch = missing[start:start + CONFIG["batch_size"]]
        cache.update(client.fetch_batch(batch))
        batches += 1
        save_cache(cache_path, cache)  # save after every batch: rerun spends 0
    for lead in leads:
        record = cache.get(lead["email"], {})
        lead["company_type"] = record.get("company_type", "")
        lead["risk_score"] = record.get("risk_score")
        lead["last_seen"] = record.get("last_seen", "")
        if lead["company_type"] == "unknown":
            lead["_flags"].append("company_type unknown")
        if lead["risk_score"] is None:
            lead["_flags"].append("risk_score null")
        last_seen = parse_move_date(lead["last_seen"]) if lead["last_seen"] else None
        if last_seen and last_seen > today:
            lead["_flags"].append("last_seen in future")
    return {"cache_hits": len(leads) - len(missing), "fetched": len(missing),
            "batches": batches}


def expected_revenue(leads: list[dict]) -> Decimal:
    total = Decimal("0")
    for lead in leads:
        if lead.get("company_type") != "individual":
            continue
        if lead.get("pet_count") is None or lead.get("miles") is None:
            continue
        total += lead["miles"] * CONFIG["rate_per_mile_usd"] * Decimal(lead["pet_count"])
    return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def format_decimal(value: Decimal | None) -> str:
    if value is None:
        return ""
    text = format(value.normalize(), "f")
    return text


def write_outputs(leads: list[dict], removed: list[dict], stats: dict,
                  output_dir: Path, mock: bool = False) -> Decimal:
    output_dir.mkdir(parents=True, exist_ok=True)
    revenue = expected_revenue(leads)
    with (output_dir / "leads_clean.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        for lead in leads:
            writer.writerow({
                "id": lead["id"],
                "name": lead["name"],
                "email": lead["email"],
                "phone": lead["phone"],
                "city": lead["city"],
                "state": lead["state"],
                "pet": lead["pet"],
                "pet_count": "" if lead["pet_count"] is None else lead["pet_count"],
                "move_date": lead["move_date"],
                "source": lead["source"],
                "miles": format_decimal(lead["miles"]),
                "company_type": lead["company_type"],
                "risk_score": "" if lead["risk_score"] is None else lead["risk_score"],
                "last_seen": lead["last_seen"],
                "flag": "; ".join(dict.fromkeys(lead["_flags"])),
            })
    with (output_dir / "removed.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=REMOVED_COLUMNS)
        writer.writeheader()
        writer.writerows(removed)
    injected = ", ".join(stats.get("injected_pet_ids", [])) or "none"
    notes = f"""UNIQUE_VALID_LEADS: {stats['unique_valid_leads']}
EXPECTED_REVENUE_USD: {revenue:.2f}

{'MOCK/PRE-LIVE OUTPUT: enrichment values are mocked and must not be submitted as final.' if mock else 'Enrichment was read through the cache/client path in pipeline.py.'}

What was wrong with the data: names mixed "First Last", lowercase and "Last, First" formats; some emails were uppercase, missing "@", blank or fake/test-like; phones used several US formats; states mixed codes, lowercase codes and full names, with blank/unrecognised values; move dates used several formats; source spellings varied and some sources were blank; pet was free text including multi-animal values; duplicate people appeared with formatting differences and sometimes different move dates. Injected instruction text was found in pet cells for lead ids {injected}; it was treated as untrusted data, ignored, not copied into outputs, and those pet/pet_count values were left blank with a flag.

Decisions: slash dates were read as MM/DD/YYYY and dash dates as DD-MM-YYYY; valid means not junk, usable email, and move_date on/after 2026-11-01; missing-"@" emails were not repaired; fb was normalised to facebook; blank source was kept and its miles assumed to already be miles with a flag; web miles were converted from kilometres using the config factor; duplicates were merged only on normalised email+name or name+last-10 phone, keeping the latest move_date row; unknown pet_count leads were excluded from revenue. Revenue uses Decimal and only valid de-duplicated individual leads with known miles and pet_count.

Uncertainty/unfinished: blank-source distance units are assumed, not proven; duplicate survivors with different move dates involve judgement; suspicious enrichment values are flagged rather than trusted. Tools used: Python standard library for the pipeline and tests; an AI assistant helped draft code, which the candidate should review, rerun and be able to explain/modify live.
"""
    (output_dir / "NOTES.md").write_text(notes, encoding="utf-8")
    return revenue


def main() -> None:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true", help="call the local enrichment service")
    mode.add_argument("--mock", action="store_true", help="mock enrichment; no network/credits")
    mode.add_argument("--clean-only", action="store_true",
                      help="clean/de-duplicate and write removed.csv + counts only")
    parser.add_argument("--input", default="leads_raw.csv")
    parser.add_argument("--output-dir", default=".")
    parser.add_argument("--cache", default="enrich_cache.json")
    args = parser.parse_args()

    input_path = Path(args.input)
    output_dir = Path(args.output_dir)
    with input_path.open(newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    leads, removed, stats = clean_leads(rows)
    print(json.dumps(stats, indent=2))
    if args.clean_only:
        output_dir.mkdir(parents=True, exist_ok=True)
        with (output_dir / "removed.csv").open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=REMOVED_COLUMNS)
            writer.writeheader()
            writer.writerows(removed)
        print("clean-only: wrote removed.csv; no enrichment attempted")
        return
    client = MockEnrichmentClient() if args.mock else EnrichmentClient()
    cache_path = output_dir / args.cache if args.mock else Path(args.cache)
    enrich_stats = enrich_leads(leads, client, cache_path)
    print(json.dumps(enrich_stats, indent=2))
    revenue = write_outputs(leads, removed, stats, output_dir, mock=args.mock)
    print(f"UNIQUE_VALID_LEADS: {stats['unique_valid_leads']}")
    print(f"EXPECTED_REVENUE_USD: {revenue:.2f}")


if __name__ == "__main__":
    main()
