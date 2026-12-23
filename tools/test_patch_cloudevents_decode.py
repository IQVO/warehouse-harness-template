#!/usr/bin/env python3
"""The fleet patch for Decode works on both variants of the helper, is idempotent, and keeps the file gofmt-shaped."""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "patch_cloudevents_decode.py")
TEMPLATE = os.path.join(HERE, "..", "templates", "cloudevents", "cloudevents.go.tmpl")

ORIGINAL = '''package cloudevents

import (
	"encoding/json"
	"errors"
	"fmt"

	ce "github.com/cloudevents/sdk-go/v2/event"
)

// Decode parses and validates a structured-mode message value.
func Decode(value []byte) (ce.Event, error) {
	var e ce.Event
	if err := json.Unmarshal(value, &e); err != nil {
		return ce.Event{}, fmt.Errorf("%w: %w", ErrNotCloudEvent, err)
	}
	return e, nil
}

var ErrNotCloudEvent = errors.New("not a cloudevent")
'''


def run(path):
    return subprocess.run([sys.executable, TOOL, path], capture_output=True, text=True)


class PatchTest(unittest.TestCase):
    def patched(self, src):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "cloudevents.go")
            open(p, "w").write(src)
            self.assertEqual(run(p).stdout.strip(), "patched")
            first = open(p).read()
            self.assertEqual(run(p).stdout.strip(), "already patched")
            self.assertEqual(open(p).read(), first)
            return first

    def test_patches_the_w_w_variant_and_adds_imports_in_order(self):
        out = self.patched(ORIGINAL)
        self.assertIn("unmarshalEnvelope(value, &e)", out)
        self.assertIn('import (\n\t"bytes"\n\t"encoding/base64"\n\t"encoding/json"\n\t"errors"\n\t"fmt"\n\n\tce ', out)
        self.assertIn("func splitData(", out)

    def test_patches_the_template(self):
        out = self.patched(open(TEMPLATE).read().replace("unmarshalEnvelope(value, &e)", "json.Unmarshal(value, &e)").split("// unmarshalEnvelope is")[0])
        self.assertIn("unmarshalEnvelope(value, &e)", out)

    def test_refuses_a_file_that_is_not_the_helper(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.go")
            open(p, "w").write("package x\n")
            self.assertEqual(run(p).returncode, 2)


if __name__ == "__main__":
    unittest.main()
