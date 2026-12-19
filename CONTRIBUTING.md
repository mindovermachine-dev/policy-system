# Contributing

Thank you for helping to improve Policy System. You need no fork and normally no pull request: you work on a branch for one issue, and CI
merges it to `main` when all checks pass.

## Make a change

1. [Set up the dev container](https://docs.mindovermachine.dev/policy-system/development/setup/).
2. Pick the next issue by the [triage rules](https://docs.mindovermachine.dev/policy-system/development/triage/). Never pick one labelled `needs-triage`.
3. Start work on it. This creates and checks out a branch:

   ```bash
   gh tt workon -i <issue-number>
   ```

4. Write the [tests](https://docs.mindovermachine.dev/policy-system/development/testing/) first, then the change. Follow the [coding standards](https://docs.mindovermachine.dev/policy-system/development/coding-standards/).
5. Commit and push as often as you like. Each push runs the quick checks and the tests of the areas that you changed:

   ```bash
   gh tt wrapup "<commit message>"
   ```

6. Deliver the issue when it is done:

   ```bash
   gh tt deliver
   ```

All checks now run, and the change merges to `main` if they pass. If one fails, nothing is merged. [Fix it](https://docs.mindovermachine.dev/policy-system/development/checks/#fix-a-failure) on the
same branch, then run `wrapup` and `deliver` again. After the merge, a [release](https://docs.mindovermachine.dev/policy-system/development/releasing/) is made automatically.

You do not need to run every check yourself. `gh insitu run trunk-worthy` runs the quick ones, and
`gh insitu run trunk-worthy test audit` runs them all.

Once a week, `scheduled-scans.yml` scans `main` for vulnerable dependencies (Python and npm), undeclared imports, dependency licences
outside the allowlist and misconfigurations in the Helm chart. A failure opens an issue labelled `needs-triage` that links the run;
see [Weekly scans](https://docs.mindovermachine.dev/policy-system/development/checks/#weekly-scans).

## Create an issue

1. Use the [issue template](.github/ISSUE_TEMPLATE/standard-mom.md), with acceptance criteria that can be tested.
2. Start the title with a type, such as `feat: ...` or `fix: ...`. The type [decides the version number](https://docs.mindovermachine.dev/policy-system/development/releasing/#how-the-version-is-chosen).
3. Add one Group, one Priority and one Severity label by the [triage rules](https://docs.mindovermachine.dev/policy-system/development/triage/). If you cannot, add `needs-triage`.

If you knowingly leave technical debt in a feature, create an issue for it before the feature is done.

For questions and ideas that are not a task, use GitHub Discussions.

## More

- [Update dependencies](https://docs.mindovermachine.dev/policy-system/development/dependencies/)
- [Change the FalkorDB image](https://docs.mindovermachine.dev/policy-system/development/falkordb-image/)
- [Test the security posture](https://docs.mindovermachine.dev/policy-system/development/security-test/)
- [All development pages](https://docs.mindovermachine.dev/policy-system/development/)
