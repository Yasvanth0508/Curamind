import argparse
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.document_collection.evidence_chunking import run

if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--document-id',action='append')
    parser.add_argument('--dry-run',action='store_true')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--resume',action='store_true',help='Reuse verified output (default)')
    modes.add_argument('--reprocess',action='store_true')
    for key in ('target','minimum','maximum','overlap'):
        parser.add_argument('--'+key,type=int)
    args = parser.parse_args()
    print(run(args.document_id,args.reprocess,args.dry_run,target=args.target,
              minimum=args.minimum,maximum=args.maximum,overlap=args.overlap))
