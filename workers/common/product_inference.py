"""One provider request per Product decision, charged through the worker's normal spend record."""
import base64
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from common import backend_auth, completion, cost, product_v2


def _grounded(packet, summary, supports):
    """Only provider-linked claims are retrieval evidence. Keep generated text distinct from source text."""
    findings, citations, sources = [], [], {}
    now = datetime.now(timezone.utc).isoformat()
    for claim, links in supports:
        claim = claim.strip()
        urls = set()
        for url, title in links:
            if not claim or not product_v2.safe_url(url):
                continue
            sources[url] = title
            urls.add(url)
            citations.append({"url": url, "title": title, "retrievedAt": now,
                              "support": claim, "type": "provider-grounding"})
        if urls:
            findings.append({"id": f"{packet['item']['id']}-{len(findings)+1}", "type": "insight",
                             "title": claim[:100], "detail": claim, "evidence": sorted(urls),
                             "value": "medium", "cost": "small", "journey": ""})
    value = {"done": bool(findings), "summary": summary, "files": [], "findings": findings,
             "journeys": [], "sources": list(sources), "citations": citations,
             "blockers": [] if findings else ["No provider-grounded claims. Refine the search question."]}
    # Public search sees no private run lessons and cannot have applied them.
    if "learningsApplied" in packet["schema"]["properties"]:
        value["learningsApplied"] = []
    return json.dumps(value)


def _question(packet):
    return ("Use web search to answer this public research question concisely. Cite each claim inline. "
            "Prefer primary sources. State dates and uncertainties. No JSON or files.\n" + packet["item"]["brief"])


def _google_supports(answer):
    metadata = answer.candidates[0].grounding_metadata
    chunks = getattr(metadata, "grounding_chunks", None) or []
    for support in getattr(metadata, "grounding_supports", None) or []:
        links = []
        for idx in support.grounding_chunk_indices or []:
            web = chunks[idx].web if 0 <= idx < len(chunks) else None
            if web:
                links.append((web.uri, web.title))
        yield str(getattr(support.segment, "text", "") or ""), links


def _google(model, packet):
    from google import genai

    from common.antigravity import _usage
    auth = backend_auth.antigravity_auth()
    options = {"api_key": backend_auth.antigravity_key()} if auth["mode"] != "adc" else {
        "project": auth["project"], "location": auth["location"]}
    if auth["mode"] in ("express", "adc"):
        options["vertexai"] = True
    search = packet["route"] == "research"
    if search:
        config = {"tools": [{"google_search": {}}]}
        # The search service gets just the planner's public question, never the repository packet.
        prompt = _question(packet)
    else:
        config = {"response_mime_type": "application/json", "response_json_schema": packet["schema"]}
        prompt = packet["prompt"]
        if packet["capture"]:
            prompt = [prompt]
            for name in packet["capture"]["images"]:
                file = Path(packet["work"]).resolve() / name
                if file.resolve() != file:
                    raise ValueError("Unsafe preview image")
                prompt.extend([name, genai.types.Part.from_bytes(data=file.read_bytes(), mime_type="image/png")])
    with genai.Client(**options) as client:
        answer = client.models.generate_content(model=model, contents=prompt, config=config)
    text = _grounded(packet, answer.text or "", _google_supports(answer)) if search else answer.text or ""
    return text, _usage(answer.usage_metadata)


def optional_fields(schema):
    if isinstance(schema,list):
        return sum(optional_fields(value) for value in schema)
    if not isinstance(schema,dict):
        return 0
    here = len(set(schema.get("properties", {})) - set(schema.get("required", [])))
    return here + sum(optional_fields(value) for key,value in schema.items() if key not in ("enum","const"))


def _plain(agent, model, packet):
    prompt = packet["prompt"] + "\nReturn only JSON matching this schema.\n" + json.dumps(packet["schema"])
    search = packet["route"] == "research"
    if search:
        prompt = _question(packet)
    claude = agent == "claude"
    content = [{"type": "text" if claude else "input_text", "text": prompt}]
    for name in (packet["capture"] or {}).get("images", []):
        file = Path(packet["work"]).resolve() / name
        if file.resolve() != file:
            raise ValueError("Unsafe preview image")
        data = base64.b64encode(file.read_bytes()).decode()
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}}
                       if claude else {"type": "input_image", "image_url": "data:image/png;base64," + data})
    messages = [{"role": "user", "content": content}]
    # 8a82b324 lost a whole prototype to one malformed JSON string. Constrain
    # typed data packets at generation. Grounded search carries citations and
    # the full architecture/review schemas can exceed provider grammar limits.
    # Always check the original contract locally, including optional fields.
    constrained = (not search and packet["route"] not in ("architecture", "round review")
                   and packet["schema"].get("type") == "object" and bool(packet["schema"].get("properties")))
    if claude:
        options = {"tools": [{"type": "web_search_20250305", "name": "web_search"}]} if search else {}
        if packet.get("effort") and re.match(r"claude-(?:sonnet|opus)-(?:5|4-[6-9])", model):
            options["output_config"] = {"effort": packet["effort"]}
        if constrained:
            from anthropic import transform_schema
            grammar = transform_schema(packet["schema"])
            # Claude rejects grammars with more than 24 optional parameters
            # before inference. The full schema travels in the prompt and
            # the caller validates the response in both modes.
            if optional_fields(grammar) <= 24:
                options.setdefault("output_config", {})["format"] = {"type": "json_schema", "schema": grammar}
        with backend_auth.claude_client() as client:
            with client.messages.stream(model=model, messages=messages, max_tokens=64000, **options) as stream:
                answer = stream.get_final_message()
        blocks = [b for b in answer.content if b.type == "text"]
        text = "".join(b.text for b in blocks)
        if search:
            supports = [(b.text, [(c.url, c.title) for c in b.citations or []
                                  if c.type == "web_search_result_location"]) for b in blocks]
            text = _grounded(packet, text, supports)
        return text, answer.usage.model_dump()
    import httpx
    options = {"tools": [{"type": "web_search"}]} if search else {"text": {"format": {"type": "json_object"}}}
    if constrained:
        from common.codex import _strictify_schema
        options["text"]["format"] = {"type": "json_schema", "name": "structured_reply", "strict": True,
                                     "schema": _strictify_schema(packet["schema"])}
    response = httpx.post("https://api.openai.com/v1/responses", timeout=None,
                          headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]},
                          json={"model": model, "input": messages, "store": False, **options})
    response.raise_for_status()
    data = response.json()
    blocks = [c for m in data["output"] if m["type"] == "message"
              for c in m["content"] if c["type"] == "output_text"]
    text = "".join(c["text"] for c in blocks)
    if constrained and text:
        from common.codex import _omit_strict_nulls
        try:
            text = json.dumps(_omit_strict_nulls(json.loads(text), packet["schema"]))
        except ValueError:
            pass  # The ordinary parser reports malformed or incomplete output below.
    if search:
        supports = []
        for block in blocks:
            start = 0
            for ref in block.get("annotations", []):
                if ref["type"] == "url_citation":
                    supports.append((block["text"][start:ref["end_index"]], [(ref["url"], ref.get("title"))]))
                    start = ref["end_index"]
        text = _grounded(packet, text, supports)
    return text, data["usage"]


def available(tier, packet):
    agent = tier["agent"]
    if tier.get("endpoint") == "local" or not tier.get("model"):
        return False
    if agent == "antigravity":
        return backend_auth.antigravity_auth()["mode"] != "none"
    if agent == "claude":
        return backend_auth.claude_credential()["ok"]
    return agent == "codex" and backend_auth.decide(agent)["mode"] == "key" and bool(os.getenv("OPENAI_API_KEY"))


def run(tier, packet):
    model = tier["model"]
    if tier["agent"] == "antigravity":
        text, usage = _google(model, packet)
    else:
        text, usage = _plain(tier["agent"], model, packet)
    value, errors = completion.parse(text, packet["schema"])
    usd = cost.price_usage(usage, model)
    return {"ok": not errors, "structured": value if not errors else None,
            "result": (value or {}).get("summary", ""), "model": model, "num_turns": 1,
            "tokens": cost.usage_tokens(usage), "cost_usd": usd, "productRoute": packet["route"],
            "status": "invalid_response" if errors else "success",
            "error": "; ".join(errors),
            "turns": [{"turn": 1, "commands": [], "tools": ["search"] if packet["route"] == "research" else [],
                       "text": packet["route"], "tokens": cost.usage_tokens(usage)}]}
