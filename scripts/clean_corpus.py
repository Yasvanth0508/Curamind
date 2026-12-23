"""Module 4 only. Ordinary runs resume verified outputs by default."""
import argparse
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.document_collection.text_cleaner import CleaningPipeline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--document-id',action='append')
    parser.add_argument('--dry-run',action='store_true')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--resume',action='store_true')
    mode.add_argument('--reprocess',action='store_true')
    args = parser.parse_args()
    pipeline = CleaningPipeline()
    print('Upstream exclusions:',pipeline.excluded)
    result = pipeline.run(args.document_id,args.dry_run,args.reprocess)
    print(result)
    return int('PROCESSING_FAILED' in result)


if __name__=='__main__':
    sys.exit(main())
