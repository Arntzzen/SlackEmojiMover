import os
import json
import time
from dotenv import load_dotenv
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError
from pathlib import Path
import argparse


def load_new_emoji(token_env: str):
    load_dotenv()
    token = os.environ.get(token_env)
    if not token:
        raise RuntimeError(f"environment variable {token_env} is not set")
    client = WebClient(token=token)
    try:
        resp = client.emoji_list()
    except SlackApiError as e:
        raise RuntimeError(f"Slack API error: {e.response.get('error')}")
    data = resp.data
    return data.get("emoji", {})


def load_old_json(old_json_path: str):
    p = Path(old_json_path)
    if not p.exists():
        raise RuntimeError(f"old JSON file not found: {old_json_path}")
    with p.open("r", encoding="utf-8") as f:
        payload = json.load(f)
    return payload.get("emoji", {}), payload


def resolve_alias_value(value: str, old_map: dict):
    # value is like 'alias:target'; follow chain to find actual URL if possible
    visited = set()
    current = value
    while isinstance(current, str) and current.startswith("alias:"):
        target = current.split(":", 1)[1]
        if target in visited:
            return value
        visited.add(target)
        current = old_map.get(target)
    return current


def compare_and_write(old_json_path: str, new_map: dict, out_path: str):
    old_map, old_payload = load_old_json(old_json_path)
    missing = {}
    for name, val in old_map.items():
        if name in new_map:
            continue
        # if alias, try to resolve to a real URL from old map
        if isinstance(val, str) and val.startswith("alias:"):
            resolved = resolve_alias_value(val, old_map)
            if isinstance(resolved, str) and not resolved.startswith("alias:"):
                missing[name] = resolved
            else:
                missing[name] = val
        else:
            missing[name] = val

    out_payload = {
        "ok": True,
        "emoji": missing,
        "cache_ts": str(time.time())
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out_payload, f, indent=2, ensure_ascii=False)
    return out_payload


def main():
    parser = argparse.ArgumentParser(description="Compare old emoji JSON with a new workspace and write missing entries")
    parser.add_argument("old_json", help="Path to exported emoji_list.json from old workspace")
    parser.add_argument("--token-env", default="NEW_SLACK_TOKEN", help="Environment variable name containing the new workspace user token (default NEW_SLACK_TOKEN)")
    parser.add_argument("--out", default="missing_emoji.json", help="Output JSON path for missing emoji")
    args = parser.parse_args()

    print("Loading emoji from new workspace using env:", args.token_env)
    new_map = load_new_emoji(args.token_env)
    print(f"New workspace has {len(new_map)} emoji entries")

    out_payload = compare_and_write(args.old_json, new_map, args.out)
    missing_count = len(out_payload.get("emoji", {}))
    print(f"Found {missing_count} emoji present in old JSON but missing in new workspace.")
    print("Wrote missing emoji to:", args.out)


if __name__ == "__main__":
    main()
