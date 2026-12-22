---
name: programming
description: "Go and Python rules: APIs newer than most training data, failures measured in generated code, and the checks to run before handoff."
user-invocable: false
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - Task
  - Skill
routing:
  force_route: true
  not_for: "go used as a verb (go ahead, go fix this); general debugging (use debugging); TypeScript and React (use frontend); lint-only or quality-gate runs (use code-quality); writing documentation content (use writing). When a dedicated language skill is installed, prefer it over this one"
  triggers:
    # Highest signal first: the routing manifest shows only the first 5 triggers not already in the description
    - golang
    - pytest
    # Go
    - .go
    - ".go files"
    - go test
    - "*_test.go"
    - "go mod"
    - gofmt
    - gopls
    - goroutine
    - channel
    - "go channel"
    - sync.Mutex
    - context.Context
    - Go code review
    - Go lint
    - "go code"
    - "go repository"
    # Python
    - python
    - ".py files"
    - pip
    - "pip install"
    - asyncio
    - fastapi
    - django
    - flask
  category: language
  pairs_with:
    - code-quality
    - testing
    - review
    - workflow
    - debugging
    - frontend
---

# Programming

Load the file for the language before you write, edit, or review code. For a dispatched worker, name this skill and that file in the prompt.

| Language | Load |
|---|---|
| Go | `references/go.md` |
| Python | `references/python.md` |
| Any other language | No reference. Follow the project's config and conventions, and run its own checks |

Code that waits, retries, locks, or queues must end: give every wait a timeout and every retry a limit.
A check that ran on zero files or zero tests proves nothing. Confirm the count.
