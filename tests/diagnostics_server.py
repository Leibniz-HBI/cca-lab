"""Local fixture for diagnostics_browser.cjs; never loads or queries a real model.

Run with the project installed in a Linux/WSL test environment. All application
data is temporary, and credentials are test-only.
"""
import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer


class OllamaFixture(BaseHTTPRequestHandler):
    def log_message(self,*args):pass

    def send_json(self,value):
        data=json.dumps(value).encode()
        self.send_response(200)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers();self.wfile.write(data)

    def do_GET(self):
        self.send_json({'models':[{'name':'diagnostic-model'}]})

    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if body.get('options',{}).get('num_ctx',8192)<32768:
            self.send_json({'message':{'content':'','thinking':'Brief thinking'},
                'prompt_eval_count':8165,'eval_count':27,'done_reason':'length'})
        else:
            samples=json.loads(body['messages'][-1]['content'])['samples']
            self.send_json({'message':{'content':json.dumps({'results':[{'id':row['id'],'labels':['A']} for row in samples]})},
                'prompt_eval_count':1000,'eval_count':50,'done_reason':'stop'})


def main():
    with tempfile.TemporaryDirectory(prefix='cca-lab-diagnostics-') as data:
        os.environ.update(CCA_LAB_DATA=data,SECRET='diagnostic-fixture-secret-0123456789012345',
                          CCA_LAB_ADMIN_USERNAME='admin',CCA_LAB_ADMIN_PASSWORD='browser-password-1234')
        from cca_lab.accounts import initialize
        from cca_lab.worker import tick
        import uvicorn
        initialize()
        model=ThreadingHTTPServer(('127.0.0.1',11439),OllamaFixture)
        model_thread=threading.Thread(target=model.serve_forever,daemon=True)
        stop=threading.Event()
        def work():
            while not stop.wait(.05):tick()
        worker=threading.Thread(target=work,daemon=True)
        model_thread.start();worker.start()
        try:
            uvicorn.run('cca_lab.api:app',host='127.0.0.1',port=8101,log_level='warning')
        finally:
            stop.set();worker.join(timeout=10)
            model.shutdown();model.server_close();model_thread.join(timeout=5)


if __name__=='__main__':main()
