#!/usr/bin/env python3
"""Build an offline review plan for offer-driven ads and landing-page JSON.

Adapted from a dealership automation workflow by Matt Tedesco. This portfolio
edition contains no Google Ads, cloud-storage, scraping, or credential code.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


MAX_HEADLINES = 15
MAX_DESCRIPTIONS = 4
HEADLINE_MAX_LEN = 30
DESCRIPTION_MAX_LEN = 90
PLACEHOLDER_RE = re.compile(r"\{([^}]+)\}")
EXAMPLES = Path(__file__).resolve().parent / "examples"


def safe_str(value: Any) -> str:
    return "" if value is None else str(value).strip()


def numeric(value: Any, field: str) -> Decimal | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} must be numeric, not boolean")
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{field} must be numeric") from exc
    if not result.is_finite() or result < 0:
        raise ValueError(f"{field} must be finite and non-negative")
    return result


def format_int(value: Any) -> str:
    number = numeric(value, "integer")
    if number is None:
        return ""
    if number != number.to_integral_value():
        raise ValueError("Integer fields must contain whole numbers")
    return str(int(number))


def format_currency(value: Any) -> str:
    number = numeric(value, "currency")
    if number is None:
        return ""
    # Never silently truncate a payment or disclaimer amount.
    if number * 100 != (number * 100).to_integral_value():
        raise ValueError("Currency fields must have no more than two decimal places")
    return f"${number:,.0f}" if number == number.to_integral_value() else f"${number:,.2f}"


def format_apr(value: Any) -> str:
    """APR is always a decimal fraction: 0.029 means 2.9%, including zero."""
    number = numeric(value, "APR")
    if number is None:
        return ""
    if number > 1:
        raise ValueError("APR must be a decimal fraction between 0 and 1")
    text = format(number * 100, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return f"{text}%"


def parse_date(value: Any, field: str) -> date:
    try:
        return date.fromisoformat(safe_str(value))
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO date (YYYY-MM-DD)") from exc


def format_date(value: Any) -> str:
    return parse_date(value, "offer end date").strftime("%m/%d/%Y") if value else ""


def populate_template(template: str, var_map: dict[str, str]) -> tuple[str, bool]:
    """Discard the whole template when any placeholder has no value."""
    valid = all(bool(var_map.get(name)) for name in PLACEHOLDER_RE.findall(template))
    result = PLACEHOLDER_RE.sub(lambda match: var_map.get(match.group(1), ""), template)
    return result, valid


def generate_ad_copy(
    templates: list[str], var_map: dict[str, str], max_count: int, max_length: int
) -> list[str]:
    """Keep ordered, complete, distinct assets that fit the configured limits."""
    results: list[str] = []
    seen: set[str] = set()
    for template in templates:
        populated, valid = populate_template(template, var_map)
        if not valid or not populated or len(populated) > max_length or populated in seen:
            continue
        seen.add(populated)
        results.append(populated)
        if len(results) >= max_count:
            break
    return results


def build_variable_map(offer: dict, dealer: dict) -> dict[str, str]:
    # Starting_MSRP is distinct from the advertised lease trim's MSRP.
    starting_msrp = offer.get("Starting_MSRP")
    if starting_msrp is None:
        starting_msrp = offer.get("MSRP")
    return {
        "Year": format_int(offer.get("Year")),
        "Make": safe_str(dealer.get("Make")),
        "Make_Short_Name": safe_str(dealer.get("Make_Short_Name")),
        "Model": safe_str(offer.get("Model")),
        "Trim": safe_str(offer.get("Trim")),
        "MSRP": format_currency(starting_msrp),
        "Lease_Payment": format_currency(offer.get("Lease_Payment")),
        "Lease_Term": format_int(offer.get("Lease_Term")),
        "Down_Payment": format_currency(offer.get("Lease_Down")),
        "Lease_Offer_End_Date": format_date(offer.get("Lease_Offer_End_Date")),
        "APR": format_apr(offer.get("APR")),
        "APR_Term": format_int(offer.get("APR_Term")),
        "APR_Offer_End_Date": format_date(offer.get("APR_Offer_End_Date")),
        "Customer_Bonus": format_currency(offer.get("Customer_Bonus")),
        "Sales_Event": safe_str(dealer.get("Sales_Event")),
        "Dealer_Name": safe_str(dealer.get("Dealer_Name")),
        "Dealer_City": safe_str(dealer.get("City")),
    }


def get_model_url(dealer: dict, model: str) -> str:
    url = safe_str(dealer.get("Model_URLs", {}).get(model) or dealer.get("Homepage"))
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError(f"{model}: configure an HTTPS model URL or homepage")
    return url


def active_offer(offer: dict, as_of: date) -> tuple[dict, list[str]]:
    """Validate a row, removing expired lease/APR fields from both outputs."""
    clean = dict(offer)
    model = safe_str(clean.get("Model"))
    if not model or not re.fullmatch(r"20\d{2}", format_int(clean.get("Year"))):
        raise ValueError("Each offer needs a Model and a four-digit model Year")
    for field in ("MSRP", "Starting_MSRP", "Customer_Bonus"):
        numeric(clean.get(field), field)
    warnings = []
    for primary, term, expiry, extra in (
        ("Lease_Payment", "Lease_Term", "Lease_Offer_End_Date", ("Lease_Down",)),
        ("APR", "APR_Term", "APR_Offer_End_Date", ()),
    ):
        fields = (primary, term, expiry) + extra
        if numeric(clean.get(primary), primary) is None:
            for field in fields:
                clean.pop(field, None)
            clean.pop("Lease_Disclaimer_Full" if primary == "Lease_Payment" else "APR_Disclaimer_Full", None)
            continue
        if not format_int(clean.get(term)) or int(format_int(clean[term])) <= 0:
            raise ValueError(f"{model}: {primary} requires a positive whole-number term")
        if primary == "APR":
            format_apr(clean[primary])
        elif numeric(clean.get("Lease_Down"), "Lease_Down") is None:
            raise ValueError(f"{model}: lease requires Lease_Down (total due at signing)")
        for field in extra:
            numeric(clean.get(field), field)
        end_date = parse_date(clean.get(expiry), expiry)
        if end_date < as_of:
            warnings.append(f"{clean['Year']} {model}: expired {primary} excluded")
            for field in fields:
                clean.pop(field, None)
            clean.pop("Lease_Disclaimer_Full" if primary == "Lease_Payment" else "APR_Disclaimer_Full", None)
    # Optional bonus must have an end date when it is used.
    if numeric(clean.get("Customer_Bonus"), "Customer_Bonus") is not None:
        end = parse_date(clean.get("Bonus_Offer_End_Date"), "Bonus_Offer_End_Date")
        if end < as_of:
            clean.pop("Customer_Bonus", None)
            clean.pop("Bonus_Disclaimer_Full", None)
            warnings.append(f"{clean['Year']} {model}: expired Customer_Bonus excluded")
    else:
        clean.pop("Customer_Bonus", None)
        clean.pop("Bonus_Disclaimer_Full", None)
    return clean, warnings


def row_has_offer(offer: dict) -> bool:
    # Zero APR is a real offer, so presence must not use truthiness.
    return any(offer.get(field) is not None for field in ("Lease_Payment", "APR", "Customer_Bonus"))


def build_landing_page_json(offers: list[dict], dealer: dict, as_of: date) -> dict:
    models = {}
    for offer in sorted(offers, key=lambda row: int(row["Year"]), reverse=True):
        model = offer["Model"]
        key = re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-")
        if key in models:
            if models[key]["model"] != model:
                raise ValueError(f"Model URL key collision: {model}")
            continue
        models[key] = {
            "year": format_int(offer["Year"]),
            "make": dealer.get("Make", ""),
            "model": model,
            "trim": safe_str(offer.get("Trim")),
            "msrp": format_currency(offer.get("MSRP")),
            "customer_bonus": format_currency(offer.get("Customer_Bonus")),
            "lease": None if offer.get("Lease_Payment") is None else {
                "payment": format_currency(offer["Lease_Payment"]),
                "term": format_int(offer["Lease_Term"]),
                "down_payment": format_currency(offer["Lease_Down"]),
                "offer_end_date": offer["Lease_Offer_End_Date"],
            },
            "apr": None if offer.get("APR") is None else {
                "rate": format_apr(offer["APR"]),
                "term": format_int(offer["APR_Term"]),
                "offer_end_date": offer["APR_Offer_End_Date"],
            },
            "disclaimers": {key: safe_str(offer[key]) for key in (
                "Lease_Disclaimer_Full", "APR_Disclaimer_Full", "Bonus_Disclaimer_Full"
            ) if safe_str(offer.get(key))},
            "url": get_model_url(dealer, model),
        }
    return {
        "as_of": as_of.isoformat(),
        "mode": "offline-review",
        "dealer": {"name": dealer.get("Dealer_Name", ""), "city": dealer.get("City", "")},
        "models": models,
    }


def build_plan(offers: list[dict], dealer: dict, templates: dict, as_of: date) -> dict:
    if not isinstance(offers, list) or not all(isinstance(row, dict) for row in offers):
        raise ValueError("Offers input must be a JSON list of objects")
    for key in ("fixed_headlines", "dynamic_headlines", "fixed_descriptions", "dynamic_descriptions"):
        if not isinstance(templates.get(key), list) or not all(isinstance(x, str) for x in templates[key]):
            raise ValueError(f"Templates must contain a list of strings for {key}")
    mapping = dealer.get("Ad_Group_To_Model")
    if not isinstance(mapping, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in mapping.items()):
        raise ValueError("Dealer input needs an Ad_Group_To_Model object")
    if len(set(mapping.values())) != len(mapping):
        raise ValueError("Each model must map to exactly one ad group")
    rows_by_model: dict[str, list[dict]] = defaultdict(list)
    warnings = []
    all_rows = []
    identities = set()
    for row in offers:
        if safe_str(row.get("Trim")).upper() == "CPO":
            continue
        clean, row_warnings = active_offer(row, as_of)
        identity = (clean["Model"], int(clean["Year"]))
        if identity in identities:
            raise ValueError(f"Duplicate model-year offer: {identity}")
        identities.add(identity)
        warnings.extend(row_warnings)
        rows_by_model[clean["Model"]].append(clean)
        all_rows.append(clean)

    ads = []
    for ad_group, model in sorted(mapping.items()):
        model_rows = sorted(rows_by_model.get(model, []), key=lambda row: int(row["Year"]), reverse=True)
        if not model_rows:
            warnings.append(f"{ad_group}: no offer row; no ad planned")
            continue
        # Match the source workflow: latest year, then older years with active offers.
        selected = model_rows[:1] + [row for row in model_rows[1:] if row_has_offer(row)]
        first_ad = True
        for offer in selected:
            variables = build_variable_map(offer, dealer)
            headlines = generate_ad_copy(
                templates["fixed_headlines"] + templates["dynamic_headlines"],
                variables, MAX_HEADLINES, HEADLINE_MAX_LEN,
            )
            descriptions = generate_ad_copy(
                templates["fixed_descriptions"] + templates["dynamic_descriptions"],
                variables, MAX_DESCRIPTIONS, DESCRIPTION_MAX_LEN,
            )
            if len(headlines) < 3 or len(descriptions) < 2:
                warnings.append(f"{offer['Year']} {model}: insufficient valid copy; no ad planned")
                continue
            ads.append({
                "ad_group": ad_group,
                "model": model,
                "year": format_int(offer["Year"]),
                "headlines": headlines,
                "descriptions": descriptions,
                "final_url": get_model_url(dealer, model),
                "replacement_candidate": first_ad,
                "labels": [as_of.strftime("%b %Y"), f"MY{format_int(offer['Year'])[-2:]}", "REVIEW REQUIRED"],
            })
            first_ad = False
    unmapped = sorted(set(rows_by_model) - set(mapping.values()))
    warnings.extend(f"{model}: no configured ad group; page data only" for model in unmapped)
    return {
        "mode": "offline-review",
        "as_of": as_of.isoformat(),
        "ads": ads,
        "warnings": warnings,
        "landing_pages": build_landing_page_json(all_rows, dealer, as_of),
    }


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offers", type=Path, default=EXAMPLES / "offers.json")
    parser.add_argument("--dealer", type=Path, default=EXAMPLES / "dealer.json")
    parser.add_argument("--templates", type=Path, default=EXAMPLES / "templates.json")
    parser.add_argument("--as-of", default=date.today().isoformat(), help="ISO date used for expiration checks and labels")
    parser.add_argument("--output-dir", type=Path, help="Optionally write a local review plan and landing-page JSON")
    parser.add_argument("--dry-run", action="store_true", help="Accepted for clarity; every run is offline")
    args = parser.parse_args(argv)
    try:
        plan = build_plan(load_json(args.offers), load_json(args.dealer), load_json(args.templates), parse_date(args.as_of, "as-of"))
        if args.output_dir:
            args.output_dir.mkdir(parents=True, exist_ok=True)
            ad_plan = {key: value for key, value in plan.items() if key != "landing_pages"}
            for filename, content in (("ad_plan.json", ad_plan), ("landing_pages.json", plan["landing_pages"])):
                (args.output_dir / filename).write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"Offline review: {len(plan['ads'])} ads, {len(plan['landing_pages']['models'])} models, {len(plan['warnings'])} warnings")
        else:
            print(json.dumps(plan, indent=2, ensure_ascii=False))
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
