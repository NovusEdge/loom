test *files:
    uv run pytest {{files}}
mod-test:
    claude plugin test .
validate:
    claude plugin validate .
