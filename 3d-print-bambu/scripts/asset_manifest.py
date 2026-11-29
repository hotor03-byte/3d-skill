"""Check declared provenance of local 3D assets without downloading or opening them."""

import argparse
from datetime import date
import json
from pathlib import Path
from urllib.parse import urlsplit
import re

from efficiency import sha256

MAX_MANIFEST_BYTES = 1024 * 1024
FLAGS = ("attribution_required", "derivatives_allowed", "commercial_print_allowed")


ASSET_SUFFIXES = {
    ".stl", ".3mf", ".step", ".stp", ".obj", ".ply", ".glb", ".gltf", ".fbx", ".off", ".blend", ".iges",
    ".jpg", ".jpeg", ".png", ".webp", ".heic", ".svg", ".tif", ".tiff", ".gif", ".mp4", ".mov", ".pdf",
    ".zip", ".7z", ".rar", ".mtl", ".bin",
}
CC_IDS = {f"CC-{terms}-{edition}": terms.split("-")
          for terms in ("BY", "BY-SA", "BY-ND", "BY-NC", "BY-NC-SA", "BY-NC-ND")
          for edition in ("3.0", "4.0")}
NOTICE_IDS = {"MIT", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0"}


def _valid_url(value) -> bool:
    if not isinstance(value, str) or re.search(r"\s", value):
        return False
    try:
        parsed = urlsplit(value)
        return parsed.scheme in {"https", "http"} and bool(parsed.hostname) and parsed.username is None
    except ValueError:
        return False


def _valid_date(value) -> bool:
    try:
        return date.fromisoformat(value).isoformat() == value
    except (TypeError, ValueError):
        return False


def _project_path(root: Path, raw: str) -> Path:
    if not isinstance(raw, str) or not raw:
        raise ValueError("empty project path")
    relative = Path(raw)
    dest = (root / relative).resolve()
    if relative.drive or relative.root or ".." in relative.parts or not dest.is_relative_to(root):
        raise ValueError("outside project")
    return dest


def _scope(root: Path, data: dict, explicit: list[str]) -> tuple[set[Path], list[dict], bool]:
    default = [raw for raw in ("references", "external", "assets/incoming") if (root / raw).is_dir()]
    directories = data.get("external_roots", default)
    if not isinstance(directories, list):
        raise ValueError("external_roots must be an array")
    required, issues = set(), []
    for raw in [*directories, *explicit]:
        folder = raw in directories
        try:
            path = _project_path(root, raw)
            if not (path.is_dir() if folder else path.is_file()):
                raise ValueError("external path missing")
            candidates = (p for p in path.rglob("*") if p.suffix.lower() in ASSET_SUFFIXES and p.is_file()) if folder else [path]
            for candidate in candidates:
                resolved = candidate.resolve()
                if not resolved.is_relative_to(root):
                    raise ValueError("external path escapes project")
                required.add(resolved)
        except (OSError, ValueError):
            issues.append({"issue": "invalid_external_scope", "path": raw})
    return required, issues, bool(directories or explicit)


def _license_issues(record: dict, use: str) -> tuple[list[str], list[str]]:
    if use == "personal":
        return [], []
    issues, obligations = [], []
    value = record.get("license")
    license_id = value.strip() if isinstance(value, str) else ""
    cc = CC_IDS.get(license_id)
    custom = re.fullmatch(r"LicenseRef-[A-Za-z0-9.-]+", license_id)
    recognized = cc is not None or license_id in NOTICE_IDS or license_id == "CC0-1.0" or bool(custom)
    if not recognized:
        issues.append("unsupported_license_identifier")
    review = record.get("license_review") or {}
    if not isinstance(review, dict):
        review = {}
    reviewer = review.get("reviewed_by")
    if (review.get("confirmed") is not True or not isinstance(reviewer, str) or not reviewer.strip()
            or not _valid_date(review.get("checked_at")) or not _valid_url(review.get("license_url"))):
        issues.append("manual_license_review_required")
    notes = review.get("notes")
    if custom and (not isinstance(notes, str) or not notes.strip()):
        issues.append("custom_license_terms_required")
    if record.get("attribution_required") is None:
        issues.append("attribution_unconfirmed")
    if cc is not None and record.get("attribution_required") is not True:
        issues.append("license_requires_attribution")
    if use in {"commercial", "commercial-derive"}:
        if not recognized or record.get("commercial_print_allowed") is not True:
            issues.append("commercial_rights_unconfirmed")
        if cc and "NC" in cc:
            issues.append("license_noncommercial")
    if use in {"derive", "commercial-derive"}:
        if not recognized or record.get("derivatives_allowed") is not True:
            issues.append("derivative_rights_unconfirmed")
        if cc and "ND" in cc:
            issues.append("license_no_derivative_distribution")
        if cc and "SA" in cc:
            obligations.append("share_alike")
            if review.get("output_license") != license_id:
                issues.append("share_alike_output_license_unconfirmed")
    if license_id in NOTICE_IDS:
        obligations.append("preserve_license_and_copyright_notices")
        if review.get("notices_included") is not True:
            issues.append("copyright_notices_unconfirmed")
    if cc:
        obligations.append("credit_author_link_license_and_identify_changes")
    return issues, obligations


def _verify(path: Path, use: str, explicit: list[str]) -> dict:
    root = path.resolve().parent
    if path.stat().st_size > MAX_MANIFEST_BYTES:
        raise ValueError("assets.json exceeds 1 MiB")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    records = data.get("assets") if isinstance(data, dict) else None
    if not isinstance(records, list) or not records:
        raise ValueError("assets must be a nonempty array")
    required, errors, has_scope = _scope(root, data, explicit)
    if use != "personal" and not has_scope:
        errors.append({"issue": "external_scope_unconfirmed"})
    attributions, obligations, seen = [], [], set()
    for i, record in enumerate(records, 1):
        if not isinstance(record, dict):
            errors.append({"asset_number": i, "issues": ["invalid_record"]})
            continue
        issues = []
        raw = record.get("file")
        if not isinstance(raw, str) or not raw:
            issues.append("missing_file")
        else:
            try:
                source = _project_path(root, raw)
            except ValueError:
                issues.append("outside_project")
            else:
                if source in seen:
                    issues.append("duplicate_file")
                elif not source.is_file():
                    issues.append("missing_file")
                elif not re.fullmatch(r"[0-9a-fA-F]{64}", str(record.get("sha256", ""))):
                    issues.append("missing_sha256")
                elif sha256(source) != record["sha256"].lower():
                    issues.append("sha256_mismatch")
                seen.add(source)
        for field in ("source_url", "author", "license"):
            if not isinstance(record.get(field), str) or not record[field].strip():
                issues.append(f"missing_{field}")
        if not _valid_date(record.get("retrieved_at")):
            issues.append("invalid_retrieved_at")
        if use != "personal" and not _valid_url(record.get("source_url")):
            issues.append("invalid_source_url")
        for field in FLAGS:
            if field not in record or (record[field] is not None and type(record[field]) is not bool):
                issues.append(f"invalid_{field}")
        licensing, terms = _license_issues(record, use)
        issues.extend(licensing)
        if issues:
            errors.append({"asset_number": i, "issues": issues})
        else:
            if record["attribution_required"]:
                attributions.append({key: record[key] for key in ("file", "source_url", "author", "license")})
            if terms:
                obligations.append({"file": raw, "license": record["license"], "terms": terms})
    errors.extend({"issue": "unlisted_external_asset", "file": unresolved.relative_to(root).as_posix()}
                  for unresolved in sorted(required - seen))
    return {"schema": 1, "ok": not errors, "use": use, "assets_checked": len(records),
            "issues": errors, "attributions": attributions,
            "obligations": obligations, "scoped_files": len(required)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--use", choices=("personal", "derive", "commercial", "commercial-derive"), required=True)
    parser.add_argument("--external", action="append", default=[], help="project-relative external file outside declared roots")
    args = parser.parse_args(argv)
    try:
        report = _verify(args.manifest, args.use, args.external)
    except (OSError, RuntimeError, ValueError) as error:
        report = {"ok": False, "issues": [{"issue": "invalid_manifest", "detail": str(error)}]}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
