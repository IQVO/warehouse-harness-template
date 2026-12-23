#!/usr/bin/env python3
"""patch_cloudevents_decode.py <cloudevents.go>: make Decode tolerant of JSON key order (harness-template decision 0003).

Rewrites the one `json.Unmarshal(value, &e)` call in Decode to `unmarshalEnvelope(value, &e)` and appends the two helper
functions, adding the `bytes` and `encoding/base64` imports if absent. Idempotent. Works on both Decode variants in the fleet
(`%w: %v` and `%w: %w`). Exit 0 changed or already patched, 2 when the file does not look like the helper.
"""
import re
import sys

HELPERS = '''
// unmarshalEnvelope is json.Unmarshal into a CloudEvent that does not depend on the order of the members or on the
// numbers inside `data` (harness-template decision 0003). The SDK's reader parses `data` as a generic value, and on a JSON number outside
// float64 (`1e700`) it fails the whole message, returns without the members that follow `data`, or cuts `data`
// short. A spec-valid event is then rejected, and a consumer that classes the rejection as "not a CloudEvent" drops
// it. When the first decode fails or yields an invalid event and the message has a `data` member, the envelope is
// decoded again WITHOUT `data`, and `data` is attached as the raw bytes it had on the wire. The retry is used only
// if it yields a valid event; otherwise the first outcome is returned unchanged.
func unmarshalEnvelope(value []byte, e *ce.Event) error {
	err := json.Unmarshal(value, e)
	if err == nil && e.Validate() == nil {
		return nil
	}
	rest, data, isBase64, ok := splitData(value)
	if !ok {
		return err
	}
	var retry ce.Event
	if json.Unmarshal(rest, &retry) != nil || attachData(&retry, data, isBase64) != nil || retry.Validate() != nil {
		return err
	}
	*e = retry
	return nil
}

// attachData sets the event's data to the raw bytes it had on the wire (base64 decoded for `data_base64`). A JSON
// `null` means no data, as in the SDK.
func attachData(e *ce.Event, data json.RawMessage, isBase64 bool) error {
	if bytes.Equal(bytes.TrimSpace(data), []byte("null")) {
		return nil
	}
	raw := []byte(data)
	if isBase64 {
		var s string
		if err := json.Unmarshal(data, &s); err != nil {
			return err
		}
		decoded, err := base64.StdEncoding.DecodeString(s)
		if err != nil {
			return err
		}
		raw = decoded
	}
	contentType := e.DataContentType()
	if contentType == "" {
		contentType = ce.ApplicationJSON
	}
	return e.SetData(contentType, raw)
}

// splitData returns the JSON object without its `data` / `data_base64` member, and that member's raw bytes. No
// number is parsed. It reports false when value is not an object, has neither member, or has both.
func splitData(value []byte) (rest []byte, data json.RawMessage, isBase64 bool, ok bool) {
	var members map[string]json.RawMessage
	if json.Unmarshal(value, &members) != nil {
		return nil, nil, false, false
	}
	plain, hasData := members["data"]
	encoded, hasBase64 := members["data_base64"]
	if hasData == hasBase64 {
		return nil, nil, false, false
	}
	delete(members, "data")
	delete(members, "data_base64")
	rest, err := json.Marshal(members)
	if err != nil {
		return nil, nil, false, false
	}
	if hasBase64 {
		return rest, encoded, true, true
	}
	return rest, plain, false, true
}
'''


def patch(src: str):
    if "func unmarshalEnvelope(" in src:
        return src, False
    m = re.search(r"func Decode\(value \[\]byte\) \(ce\.Event, error\) \{.*?\n\}\n", src, re.S)
    if not m or src.count("json.Unmarshal(value, &e)") != 1:
        raise SystemExit(2)
    body = m.group(0).replace("json.Unmarshal(value, &e)", "unmarshalEnvelope(value, &e)")
    out = src[: m.start()] + body + src[m.end():] + HELPERS
    imp = re.search(r"import \(\n(.*?)\n\)", out, re.S)
    groups = imp.group(1).split("\n\n")
    std = [l for l in groups[0].split("\n") if l.strip()]
    for pkg in ("bytes", "encoding/base64"):
        if f'\t"{pkg}"' not in std:
            std.append(f'\t"{pkg}"')
    std.sort(key=lambda l: l.strip().strip('"'))
    groups[0] = "\n".join(std)
    out = out[: imp.start(1)] + "\n\n".join(groups) + out[imp.end(1):]
    return out, True


if __name__ == "__main__":
    path = sys.argv[1]
    src = open(path).read()
    out, changed = patch(src)
    if changed:
        open(path, "w").write(out)
    print("patched" if changed else "already patched")
