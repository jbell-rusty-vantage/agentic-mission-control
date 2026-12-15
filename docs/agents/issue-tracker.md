# Mission Control issue tracker

Search [private BellLabs Issues](https://github.com/jbell-rusty-vantage/belllabs-design/issues) for the build ID, historical alias or implementation path. Use the GitHub connector or authenticated GitHub CLI. From any checkout, keep the repository explicit.

```sh
gh issue list --repo jbell-rusty-vantage/belllabs-design --state all --search "MCB-139 in:title,body"
gh issue view 194 --repo jbell-rusty-vantage/belllabs-design --comments
gh api repos/jbell-rusty-vantage/belllabs-design/issues/194/dependencies/blocked_by --paginate
```

`GH-194` is the tracker ID, `MCB-139` the build card and `OVE-325` its historical alias. `./dev context GH-194` reads the local card with `DEV_SPECS_DIR` set. GitHub owns current status, assignees, parent links and blockers. Use the build card for scope and acceptance evidence. On an access failure, report the unavailable tracker. Never create a replacement issue in the public code repository or copy private issue text there.

For an approved cut, follow the [build issue workflow](../../../../belllabs-design/shared/interviews/specs/issues/README.md) in belllabs-design. Keep the implementation repository and path in the issue. Use the project label `project: Mission Control`, an appropriate priority and the existing triage labels. The category labels are `Feature` and `bug`. Triage states include `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human` and `wontfix`. Treat `imported:` labels as historical. Confirm acceptance before closing work.

## Wayfinding operations

Use an approved parent issue for the map and native sub-issues for its decisions. Check the parent, open blockers, assignments and review holds before claiming work. Follow the same private repository target for every write. Public pull requests stay in their implementation repository and are outside internal issue triage.
