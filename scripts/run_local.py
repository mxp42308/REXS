"""Cross-platform local launcher with an optional hidden API-key prompt."""
import argparse
import getpass
import os
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def load_dotenv(path=None):
    """Load KEY=VALUE pairs from .env into os.environ if not already set."""
    env_path=Path(path) if path else ROOT/'.env'
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding='utf-8').splitlines():
        line=raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, _, value=line.partition('=')
        key=key.strip()
        if not key or key in os.environ:
            continue
        value=value.strip()
        if len(value)>=2 and value[0]==value[-1] and value[0] in '"\'':
            value=value[1:-1]
        os.environ[key]=value


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prompt-key',action='store_true',help='Ask for a Jev key without echoing it or saving it to disk, if no key is already configured.')
    parser.add_argument('--port',type=int,default=8000)
    args=parser.parse_args(argv)
    if not 1<=args.port<=65535: parser.error('--port must be between 1 and 65535.')
    load_dotenv()
    if args.prompt_key and not os.environ.get('TYPESAFE_API_KEY','').strip():
        if not sys.stdin.isatty():
            parser.error('The hidden key prompt needs an interactive terminal. Use the server environment variable instead.')
        key=getpass.getpass('Jev API key (hidden): ').strip()
        if not key: parser.error('No key entered. Omit --prompt-key to view the interface without Jev.')
        os.environ['TYPESAFE_API_KEY']=key
    if str(ROOT) not in sys.path: sys.path.insert(0,str(ROOT))
    import uvicorn
    uvicorn.run('rexs.app:app',host='127.0.0.1',port=args.port)


if __name__=='__main__': main()
