"""Read an OpenAPI file and give back flat, easy-to-check endpoints."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "sources" / "sarvam_openapi.json"
METHODS = ("get", "post", "put", "patch", "delete")


class Spec:
    def __init__(self, path=SPEC):
        self.doc = json.loads(Path(path).read_text(encoding="utf-8"))
        self.schemas = self.doc["components"]["schemas"]

    def resolve(self, node):
        while "$ref" in node:
            extra = {k: v for k, v in node.items() if k != "$ref"}
            node = {**self.schemas[node["$ref"].split("/")[-1]], **extra}
        return node

    def enum(self, node):
        node = self.resolve(node)
        if "enum" in node:
            return node["enum"]
        for key in ("anyOf", "oneOf", "allOf"):
            for part in node.get(key, []):
                found = self.enum(part)
                if found:
                    return found
        return None

    def _type(self, node):
        node = self.resolve(node)
        kind = node.get("type")
        if isinstance(kind, list):
            kind = next((k for k in kind if k != "null"), None)
        if kind:
            return kind
        for key in ("anyOf", "oneOf", "allOf"):
            for part in node.get(key, []):
                found = self._type(part)
                if found and found != "null":
                    return found
        return "string"

    def params(self, op):
        out = {}
        for p in op.get("parameters", []):
            if p["name"].lower() == "api-subscription-key":
                continue
            node = self.resolve(p.get("schema", {}))
            out[p["name"]] = self._flat(node, p.get("description") or node.get("description"),
                                        p.get("required", False), p["in"])
        for content in op.get("requestBody", {}).get("content", {}).values():
            body = self.resolve(content["schema"])
            for name, raw in body.get("properties", {}).items():
                node = self.resolve(raw)
                out[name] = self._flat(node, node.get("description"), name in body.get("required", []), "body")
        return out

    def _flat(self, node, description, required, where):
        flat = {"type": self._type(node), "required": required, "in": where, "description": description or ""}
        if self.enum(node):
            flat["enum"] = self.enum(node)
        for key in ("default", "minimum", "maximum", "minLength", "maxLength"):
            if node.get(key) is not None:
                flat[key] = node[key]
        return flat

    def endpoints(self):
        out = []
        for path, item in self.doc["paths"].items():
            for method in METHODS:
                if method not in item:
                    continue
                op = item[method]
                out.append({
                    "id": f"{method.upper()} {path}", "method": method.upper(), "path": path,
                    "operation": op.get("operationId", ""), "summary": op.get("summary", ""),
                    "description": op.get("description") or "", "deprecated": bool(op.get("deprecated")),
                    "content_type": next(iter(op.get("requestBody", {}).get("content", {})), None),
                    "params": self.params(op), "statuses": sorted(op.get("responses", {})),
                })
        return out

    def by_id(self):
        return {e["id"]: e for e in self.endpoints()}
