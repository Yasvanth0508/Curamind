"""Offline extraction. Verified outputs are skipped on all normal runs."""
from pathlib import Path
import argparse
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.document_collection.document_extractor import DocumentExtractor


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--document-id',action='append')
    parser.add_argument('--dry-run',action='store_true')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--resume',action='store_true',help='Skip verified outputs (default)')
    modes.add_argument('--reprocess',action='store_true',help='Explicitly replace selected verified outputs')
    args = parser.parse_args()
    if args.reprocess and not args.document_id:
        parser.error('--reprocess requires --document-id')
    result = DocumentExtractor().run(args.document_id,args.reprocess,args.dry_run)
    print(result)
    return int(any(key not in ('EXTRACTED','ELIGIBLE') for key in result))


if __name__ == '__main__':
    sys.exit(main())
