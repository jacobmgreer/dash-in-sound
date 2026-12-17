#!/usr/bin/env python3
"""
[HUGGING FACE PUBLISH]
--------------------------------------------
PURPOSE: Uploads the per-type dashboard exports to the HF dataset read by
dash-in-sight (hf://datasets/jacobmgreer/in-sound/<TYPE>/dashboard_export_<type>.parquet).

RUN (from in-SOUND, token from `huggingface-cli login` or HF_TOKEN):
    uv run --with huggingface_hub python publish_hf.py --dry-run
    uv run --with huggingface_hub python publish_hf.py
"""

import argparse
import os
import sys

REPO_ID = os.environ.get("IN_SOUND_HF_REPO", "jacobmgreer/in-sound")

ARTIFACTS = os.environ.get(
    "IN_SOUND_ARTIFACTS",
    "/Users/hal9000/Documents/GitHub/dash-in-sound/data",
)

ENTITIES = ("ARTIST", "LABEL", "MASTER", "RELEASE")


def main() -> int:

    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="list files without uploading")
    args = parser.parse_args()

    files = []
    for entity in ENTITIES:
        name = f"dashboard_export_{entity.lower()}.parquet"
        path = os.path.join(ARTIFACTS, entity, name)
        if not os.path.exists(path):
            print(f"missing: {path}", file=sys.stderr)
            return 1
        files.append((path, f"{entity}/{name}"))

    for path, target in files:
        print(f"{path} -> {REPO_ID}:{target} ({os.path.getsize(path) / 1e6:.1f} MB)")

    if args.dry_run:
        return 0

    from huggingface_hub import CommitOperationAdd, HfApi

    HfApi().create_commit(
        repo_id=REPO_ID,
        repo_type="dataset",
        operations=[CommitOperationAdd(path_in_repo=t, path_or_fileobj=p) for p, t in files],
        commit_message="Update per-type dashboard exports",
    )
    print("published")
    return 0


if __name__ == "__main__":
    sys.exit(main())
