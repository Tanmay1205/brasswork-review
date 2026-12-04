# Brasswork Makerspace — AI-Assisted Application Review Tool

A CLI pipeline and local review workflow that validates makerspace applications, checks deterministic eligibility rules, and drafts reviewer notes so staff can make informed human decisions.

## Setup

```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
pip install -e .