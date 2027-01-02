#!/usr/bin/env python3
"""Self-test of templates/contracts/rest_consumer_contract_test.go.tmpl.

Renders the skeleton next to a toy gateway in a throwaway module and proves:
  1. the rendered test compiles and passes on a DTO that matches the pinned spec;
  2. R4 bites: a DTO field whose type disagrees with the spec fails, for each spec type.
Needs go and module download access. Run from the template root:
  python3 tools/test_rest_contract_template.py
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "templates/contracts/rest_consumer_contract_test.go.tmpl"
KIN = "github.com/getkin/kin-openapi v0.154.0"
PLACEHOLDERS = {
    "PRODUCER": "quotes",
    "EXAMPLE_SUCCESS_FIXTURE": "quote-response.example",
    "CALL": "Quote",
    "FIELD": "Ref",  # R3 compares it with "", so no R4 case retypes it
    "RESPONSE_SCHEMA": "QuoteResponse",
    "RESPONSE_DTO": "quoteResponse",
}
SPEC = """openapi: 3.0.3
info: {title: quotes, version: "1"}
paths:
  /delivery-quotes:
    post:
      responses:
        "200": {description: ok}
components:
  schemas:
    QuoteResponse:
      type: object
      required: [ref, id, count, price, express, lines]
      properties:
        ref: {type: string}
        id: {type: string}
        count: {type: integer}
        price: {type: number}
        express: {type: boolean}
        lines: {type: array, items: {type: string}}
        note: {type: string, nullable: true}
"""
FIXTURE = '{"ref":"r-1","id":"q-1","count":2,"price":1.5,"express":true,"lines":["a"]}'
# field -> (Go type, json name)
DTO = {"Ref": ("string", "ref"), "ID": ("string", "id"), "Count": ("int", "count"), "Price": ("float64", "price"),
       "Express": ("bool", "express"), "Lines": ("[]string", "lines"), "Note": ("*string", "note")}
GATEWAY = """package quotes_test

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"testing"
)

var (
	errRejected    = errors.New("rejected")
	errUnavailable = errors.New("unavailable")
)

type quoteResponse struct {
%s}

type gateway struct{ url string }

func newGateway(_ *testing.T, url string) gateway { return gateway{url: url} }

func (g gateway) Quote(ctx context.Context) (quoteResponse, error) {
	var out quoteResponse
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, g.url+"/delivery-quotes", nil)
	if err != nil {
		return out, errUnavailable
	}
	res, err := http.DefaultClient.Do(req)
	if err != nil {
		return out, errUnavailable
	}
	defer res.Body.Close()
	switch {
	case res.StatusCode == http.StatusUnprocessableEntity:
		return out, errRejected
	case res.StatusCode != http.StatusOK:
		return out, errUnavailable
	}
	// A wrong-typed field is R4's finding, not R3's: keep decoding past it.
	var typeErr *json.UnmarshalTypeError
	if err := json.NewDecoder(res.Body).Decode(&out); err != nil && !errors.As(err, &typeErr) {
		return out, errUnavailable
	}
	return out, nil
}
"""


def render(module: Path, dto: dict[str, tuple[str, str]]) -> None:
    body = re.sub(r"\{\{([A-Z_]+)\}\}", lambda m: PLACEHOLDERS[m.group(1)], TEMPLATE.read_text())
    fields = "".join(f'\t{name} {kind} `json:"{tag}"`\n' for name, (kind, tag) in dto.items())
    (module / "testdata").mkdir()
    (module / "go.mod").write_text(f"module example.com/quotes\n\ngo 1.27\n\nrequire {KIN}\n")
    (module / "contract_test.go").write_text(body)
    (module / "gateway_test.go").write_text(GATEWAY % fields)
    (module / "testdata/quotes.openapi.yaml").write_text(SPEC)
    (module / "testdata/quote-response.example.json").write_text(FIXTURE)


def go_test(dto: dict[str, tuple[str, str]]) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as tmp:
        module = Path(tmp)
        render(module, dto)
        env = dict(os.environ, GOFLAGS="-mod=mod", GOWORK="off")
        tidy = subprocess.run(["go", "mod", "tidy"], cwd=module, capture_output=True, text=True, env=env)
        if tidy.returncode:
            return tidy
        return subprocess.run(["go", "test", "-count=1", "./..."], cwd=module, capture_output=True, text=True, env=env)


class RESTContractTemplate(unittest.TestCase):
    def test_rendered_template_passes_on_a_matching_dto(self):
        p = go_test(DTO)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_r4_fails_a_field_typed_against_the_spec(self):
        for field, wrong, want in (("ID", "int", "is a string in the spec"),
                                   ("Count", "string", "is numeric in the spec"),
                                   ("Price", "bool", "is numeric in the spec"),
                                   ("Express", "string", "is a boolean in the spec"),
                                   ("Lines", "string", "is an array in the spec"),
                                   ("Note", "*int", "is a string in the spec")):
            with self.subTest(field=field):
                p = go_test(dict(DTO, **{field: (wrong, DTO[field][1])}))
                self.assertNotEqual(p.returncode, 0, f"{field} as {wrong} passed")
                self.assertIn(want, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
