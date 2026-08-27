"""Independently verify a content-addressed Dataset Manifest and all references."""

from __future__ import annotations

import argparse
from pathlib import Path

from quant.data import resolve_dataset_alias, verify_dataset


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--dataset-id")
    selection.add_argument("--alias")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    dataset_id = args.dataset_id
    if dataset_id is None:
        dataset_id = resolve_dataset_alias(data_root=args.data_root, alias=args.alias)
    result = verify_dataset(data_root=args.data_root, dataset_id=dataset_id)
    print(f"dataset verified: {result.dataset_id}")
    print(f"manifest_sha256: {result.manifest_sha256}")
    print(
        f"partitions={result.partition_count} rows={result.row_count} "
        f"warnings={result.warning_count}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
