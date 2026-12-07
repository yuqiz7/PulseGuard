#!/usr/bin/env bash
# AI-generated: Claude (Anthropic)
# Runs the full build and copies the coverage, style and static analysis reports into reports/.
# Usage (from the repository root): bash scripts/update-reports.sh
set -euo pipefail

if [ "${OS:-}" = "Windows_NT" ]; then
  cmd //c mvnw.cmd clean verify
else
  ./mvnw clean verify
fi

rm -rf reports/jacoco
cp -r target/site/jacoco reports/jacoco
cp target/checkstyle-result.xml reports/checkstyle-result.xml
cp target/pmd.xml reports/pmd/pmd.xml
echo "Reports updated in reports/"
