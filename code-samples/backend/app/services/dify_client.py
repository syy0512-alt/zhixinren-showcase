import json
import asyncio
import requests
from typing import AsyncGenerator, Optional, Dict, Any
# settings 在后端目录 app/config.py
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(r"<PROJECT_ROOT>\backend").resolve()))
from app.config import settings

# 工作流中真正作为「对用户可见回复」的节点 ID。
# Dify streaming 的 text_chunk 事件会把所有产出文本的节点（安全审核/子问题/知识检索/咨询师回复…）
# 都推送出来，必须按 from_variable_selector[0] 过滤，否则会把 PROCEED、子问题、知识库原文 JSON
# 全部拼到用户可见的回复里。
_RESPONSE_NODE_IDS = frozenset({"counselor_response", "crisis_response"})


def _extract_text_chunk_only_from_response_nodes(evt: dict) -> str:
    """从 text_chunk 事件中提取文本，但仅保留属于咨询师/危机回复节点的块。

    Dify workflow streaming 的 text_chunk 事件结构：
        {"event": "text_chunk", "data": {"text": "...", "from_variable_selector": ["node_id", "var"]}}
    其中 from_variable_selector[0] 是产出该文本的节点 ID。
    若 from_variable_selector 缺失（兼容旧版/其他事件），则原样返回文本。
    """
    data = evt.get("data") if isinstance(evt.get("data"), dict) else {}
    text = data.get("text") or evt.get("text") or ""
    if not isinstance(text, str) or not text:
        return ""
    fvs = data.get("from_variable_selector")
    if isinstance(fvs, list) and fvs:
        node_id = fvs[0]
        if node_id not in _RESPONSE_NODE_IDS:
            return ""
    return text



class DifyWorkflowClient:
    """ Dify 工作流 API 客户端（requests 同步版本）。
    不用 httpx 的原因：Dify 对 httpx 默认请求头生成的签名 / 重定向路径有 401 bug，
    用 requests 始终 200。通过 asyncio.to_thread 在 fastapi 协程里跑同步阻塞 HTTP，
    对单用户并发足够（聊天 IO 密集型，to_thread 成本可忽略）。"""

    def __init__(self, override_base: Optional[str] = None, override_key: Optional[str] = None):
        self.base = (override_base or settings.DIFY_API_BASE or "").rstrip("/")
        self.key = override_key or settings.DIFY_API_KEY

    # -------- blocking (通过 streaming 模拟，绕过原生 blocking 30s RST) --------
    async def run_workflow_blocking(self, inputs: Dict[str, Any], user_id: str = "anon") -> Dict[str, Any]:
        last_meta: Dict[str, Any] = {}
        chunks: list[str] = []
        async for piece in self.run_workflow_stream(inputs, user_id):
            if isinstance(piece, str):
                if piece.startswith("\n__META__"):
                    try:
                        last_meta = json.loads(piece[len("\n__META__"):])
                    except Exception:
                        pass
                else:
                    chunks.append(piece)
        # 关键修复：如果 Dify 因为 safety_action=INTERRUPT / 节点异常等导致
        # final_response 为空，fallback 到 SSE message 拼接文本（Dify 的安全回复文本）
        outputs = last_meta.get("outputs") if isinstance(last_meta, dict) else None
        if isinstance(outputs, dict):
            fr = outputs.get("final_response")
            if not fr:
                fallback = "".join(chunks).strip()
                if fallback:
                    outputs["final_response"] = fallback
                    last_meta["outputs"] = outputs
        if isinstance(last_meta, dict) and (last_meta.get("outputs") or chunks):
            return last_meta
        return {"outputs": last_meta if last_meta else {}, "final_response": "".join(chunks)}

    # -------- streaming SSE --------
    async def run_workflow_stream(self, inputs: Dict[str, Any], user_id: str = "anon") -> AsyncGenerator[str, None]:
        body = {"inputs": inputs, "response_mode": "streaming", "user": str(user_id)}
        headers = {
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "Cache-Control": "no-cache",
        }
        target_url = f"{self.base}/workflows/run"

        q: asyncio.Queue = asyncio.Queue(maxsize=2048)
        FIN = object()

        def _parse_chunk(evt: dict) -> str:
            """从一个 SSE event dict 抽文本块（兼容多种事件格式）。"""
            evt_type = evt.get("event")
            data = evt.get("data") if isinstance(evt.get("data"), dict) else {}
            # Dify workflow streaming mode -> event:message / answer=chunk
            if evt_type == "message":
                ans = evt.get("answer") or data.get("text") or ""
                return ans if isinstance(ans, str) else ""
            # Dify text_chunk / node text chunk —— 仅保留咨询师/危机回复节点的文本，
            # 避免把安全审核结果、子问题、知识库原文等内部节点输出拼到用户可见回复中。
            if evt_type == "text_chunk":
                return _extract_text_chunk_only_from_response_nodes(evt)
            # advanced-chat / chat mode fallback
            if evt_type == "agent_message":
                ans = evt.get("answer") or data.get("text") or ""
                return ans if isinstance(ans, str) else ""
            return ""

        def _sync_sse():
            text_streamed_nodes = set()  # 已通过 text_chunk 流式输出的节点
            try:
                r = requests.post(target_url, headers=headers, json=body, stream=True, timeout=(10, 300))
                if r.status_code >= 400:
                    q.put_nowait(RuntimeError(f"Dify HTTP {r.status_code}: {r.text[:300]}"))
                    return
                for raw_line in r.iter_lines(decode_unicode=True):
                    line = (raw_line or "").strip()
                    if not line:
                        continue
                    if line.startswith("data:"):
                        raw = line[5:].strip()
                    else:
                        raw = line
                    if raw in ("[DONE]", ""):
                        continue
                    try:
                        evt = json.loads(raw)
                    except Exception:
                        continue
                    evt_type = evt.get("event")
                    # chunk 下发
                    chunk = _parse_chunk(evt)
                    if chunk:
                        if evt_type == "text_chunk":
                            fvs = (evt.get("data") or {}).get("from_variable_selector")
                            if isinstance(fvs, list) and fvs:
                                text_streamed_nodes.add(fvs[0])
                        q.put_nowait(chunk)
                    # V8.0 修复：crisis_response 等节点不推 text_chunk（整段文本在 node_finished），
                    # 若该回复节点无流式输出，则从 node_finished.outputs 兜底采集，避免危机回复为空
                    if evt_type == "node_finished":
                        nd = evt.get("data") or {}
                        node_id = nd.get("node_id") or evt.get("node_id")
                        if node_id in _RESPONSE_NODE_IDS and node_id not in text_streamed_nodes:
                            outs = nd.get("outputs") if isinstance(nd.get("outputs"), dict) else {}
                            t = outs.get("text") or outs.get("final_response") or ""
                            if isinstance(t, str) and t.strip():
                                q.put_nowait(t)
                    # 事件终点
                    if evt_type == "workflow_finished":
                        meta = evt.get("data", {})
                        q.put_nowait(f"\n__META__{json.dumps(meta, ensure_ascii=False)}")
                    elif evt_type == "error":
                        q.put_nowait(RuntimeError(f"Dify workflow error: {evt.get('message', '未知错误')}"))
            except Exception as e:
                q.put_nowait(RuntimeError(f"SSE iter error: {e}"))
            finally:
                q.put_nowait(FIN)

        worker = asyncio.create_task(asyncio.to_thread(_sync_sse))
        try:
            while True:
                item = await q.get()
                if item is FIN:
                    break
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            if not worker.done():
                worker.cancel()

    # ------------ archive_service 用的一次性 synchronous blocking 调用 ------------
    def run_workflow_once_sync(self, inputs: Dict[str, Any], *, url: Optional[str] = None,
                                token: Optional[str] = None, user: str = "agent-bg",
                                timeout_read: int = 300) -> Dict[str, Any]:
        """调 streaming 模式模拟 blocking，绕开原生 blocking 30s RST。同步版本，直接在普通线程里跑。"""
        target_url = (url or f"{self.base}/workflows/run") if url and url.strip() else f"{self.base}/workflows/run"
        hdr = {
            "Authorization": f"Bearer {(token or self.key)}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "Cache-Control": "no-cache",
        }
        r = requests.post(
            target_url,
            headers=hdr,
            json={"inputs": inputs, "response_mode": "streaming", "user": str(user)},
            stream=True,
            timeout=(10, timeout_read),
        )
        if r.status_code >= 400:
            raise RuntimeError(f"Dify HTTP {r.status_code}: {r.text[:300]}")
        last_meta: Dict[str, Any] = {}
        chunks: list[str] = []
        for raw_line in r.iter_lines(decode_unicode=True):
            line = (raw_line or "").strip()
            if not line:
                continue
            if line.startswith("data:"):
                raw = line[5:].strip()
            else:
                raw = line
            if raw in ("[DONE]", ""):
                continue
            try:
                evt = json.loads(raw)
            except Exception:
                continue
            evt_type = evt.get("event")
            data = evt.get("data") if isinstance(evt.get("data"), dict) else {}
            # 收集文本块（和上面 stream 同样的兼容逻辑）
            if evt_type == "message":
                ans = evt.get("answer") or data.get("text") or ""
                if isinstance(ans, str) and ans:
                    chunks.append(ans)
            elif evt_type == "text_chunk":
                # 同样过滤，仅保留咨询师/危机回复节点文本，避免污染 fallback 拼接
                t = _extract_text_chunk_only_from_response_nodes(evt)
                if isinstance(t, str) and t:
                    chunks.append(t)
            elif evt_type == "agent_message":
                ans = evt.get("answer") or data.get("text") or ""
                if isinstance(ans, str) and ans:
                    chunks.append(ans)
            if evt_type == "workflow_finished":
                last_meta = evt.get("data") or {}
                break
            if evt_type == "error":
                raise RuntimeError(f"Dify workflow error: {evt.get('message', '未知错误')}")
        # safety / INTERRUPT 等情况下 final_response 为空时，fallback 到 SSE 文本拼接
        outputs = last_meta.get("outputs") if isinstance(last_meta, dict) else None
        if isinstance(outputs, dict):
            fr = outputs.get("final_response")
            if not fr:
                fb = "".join(chunks).strip()
                if fb:
                    outputs["final_response"] = fb
                    last_meta["outputs"] = outputs
        if last_meta.get("outputs"):
            return last_meta
        return {"outputs": last_meta if last_meta else {}, "final_response": "".join(chunks).strip()}
