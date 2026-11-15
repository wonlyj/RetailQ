import asyncio
import json
import threading

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse


class ControlledUpstream:
    def __init__(self, *, status=200, text=None, chunks=None, gated=False, finish_reason="stop", tool=False, nonstream_delay=0, terminal=True):
        self.status = status
        self.text = text if text is not None else json.dumps({
            "order_id": "00123", "request_type": "exchange", "expected_solution": "换成42码",
        }, ensure_ascii=False)
        self.chunks = ["您好", "，请问有什么购物问题？"] if chunks is None else chunks
        self.gated = gated
        self.finish_reason = finish_reason
        self.tool = tool
        self.nonstream_delay = nonstream_delay
        self.terminal = terminal
        self.requests = []
        self.release = threading.Event()
        self.finished = threading.Event()
        self.closed = threading.Event()
        self.app = FastAPI()

        @self.app.post("/v1/chat/completions")
        async def chat(request: Request):
            body = await request.json()
            self.requests.append((body, dict(request.headers)))
            if self.status != 200:
                return JSONResponse({"error": {"message": "sensitive-upstream-secret", "type": "test_error"}}, status_code=self.status)
            if not body.get("stream"):
                if self.nonstream_delay:
                    await asyncio.sleep(self.nonstream_delay)
                if '[workflow_resolve]' in body['messages'][0].get('content',''):
                    data=next((m['content'] for m in reversed(body['messages']) if m.get('content','').startswith('[context_data]')),None)
                    question=body['messages'][json.loads(data.split('\n',1)[1])['current_question_index']]['content'] if data else next(m['content'] for m in reversed(body['messages']) if m['role']=='user')
                    content=json.dumps({'resolved_question':question},ensure_ascii=False)
                elif '[workflow_intent]' in body['messages'][0].get('content',''):
                    content='{"intent":"订单","confidence":0.9}'  # Controlled protocol, not semantics.
                elif '[workflow_agent]' in body['messages'][0].get('content',''):
                    content='{"actions":[]}'
                else: content=self.text
                return {"id": "chatcmpl-test", "object": "chat.completion", "created": 0, "model": "test-model",
                        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}]}

            async def stream():
                def event(delta, reason=None):
                    return "data: " + json.dumps({"id": "chatcmpl-test", "object": "chat.completion.chunk",
                        "created": 0, "model": "test-model", "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}) + "\n\n"
                try:
                    for i, chunk in enumerate(self.chunks):
                        if i and self.gated:
                            while not self.release.is_set():
                                await asyncio.sleep(0.01)
                        if self.tool:
                            yield event({"tool_calls": [{"index": 0, "id": "call-test", "type": "function",
                                          "function": {"name": "forbidden", "arguments": "{}"}}]})
                        else:
                            yield event({"content": chunk})
                    if self.terminal:
                        yield event({}, self.finish_reason)
                        yield "data: [DONE]\n\n"
                    self.finished.set()
                finally:
                    self.closed.set()
            return StreamingResponse(stream(), media_type="text/event-stream")

    @property
    def request_count(self):
        return len(self.requests)
