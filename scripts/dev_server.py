import os,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import uvicorn
port=int(os.getenv('PORT','3000'))
# Preview launchers may supply --port; tolerate --host options.
if '--port' in sys.argv:port=int(sys.argv[sys.argv.index('--port')+1])
uvicorn.run('ci_studio.app:app',host='0.0.0.0',port=port)
