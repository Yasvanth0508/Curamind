"""Approved Option B acquisition. No parameters retrieves all; reruns always verify first."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.document_collection.document_downloader import DocumentDownloader


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--document-id', action='append', help='Repeat for a subset')
    parser.add_argument('--dry-run', action='store_true', help='Check selection only; no network or writes')
    parser.add_argument('--resume', action='store_true', help='Verify and skip unchanged originals (also the default)')
    args = parser.parse_args()
    try:
        summary = DocumentDownloader().run(args.document_id,args.dry_run)
    except Exception as exc:
        print('Acquisition stopped. Check configuration and permissions:',type(exc).__name__)
        return 2
    print(dict(summary))
    return int(any(key not in ('DOWNLOADED','ELIGIBLE') for key in summary))


if __name__ == '__main__':
    sys.exit(main())
