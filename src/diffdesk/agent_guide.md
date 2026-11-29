# diffdesk: guide for coding agents

diffdesk is a local review desk for commits. For each change, you make a commit
and write one subject file: the commit range and your reasons. A person reads
the reasons and the diff in the browser. The person accepts the change, rejects
it, or asks for a change. The person can also write a comment, write line
comments on single lines of the diff, and edit the new version of a file. You
read the verdicts, the line comments and the edits back with one command.

## Steps

`REVIEW_ROOT` is optional. Without it, diffdesk uses `$DIFFDESK_ROOT`. Else it
checks the current folder and each parent folder up to the top folder of the
git work tree (outside git, only the current folder): a folder with
`diffdesk.toml` is the root, else its `review` subfolder is the root if that
holds `diffdesk.toml`. The nearest match wins. If none is found, `diffdesk init`
creates `review` in the top folder of the git work tree (outside git, in the
current folder), and the other commands stop with an error.

1. Make one commit for each change. Do not put unrelated changes in one commit.

2. Write a subject for the commit:

       diffdesk add REVIEW_ROOT --repo REPO --id FIX-12 \
           --title "Keep the last page in the pager" \
           --summary "The loop stopped one page early; it now includes the last page." \
           --why-file why.md

   - By default the diff is `HEAD^..HEAD`. Use `--commit REV` for another commit, or
     `--base REV --head REV` for a range.
   - diffdesk gets the full commit IDs, the repository path and the changed
     files from git, and checks the subject against the schema.
   - `--why-file -` reads the reasons from standard input. `--why TEXT` gives
     them on the command line.
   - Other options: `--package`, `--priority`, `--recommended`, `--tag`
     (repeatable), `--branch`, `--answers PACKAGE/ID` (repeatable, see step 5),
     `--json` (print the subject).
   - diffdesk does not replace an existing subject. If you rewrite the commit
     (rebase or amend), run the same command with `--force` to point the
     subject at the new commit.

3. Ask the person to review: `diffdesk serve REVIEW_ROOT --open`.

4. Read the subjects that wait for you:

       diffdesk reviews REVIEW_ROOT --waiting

5. For each subject, read `verdict`, `comment`, `line_comments` and `edits` in
   the output. Do what they ask. Make a new commit and add a new subject for
   it with `--answers PACKAGE/ID`, the `package` and `id` of the old subject.
   Then the old subject no longer waits for you. Name the old subject ID in
   `why`.

The person can also paste a prompt from diffdesk into your chat, or start you
with it. That prompt holds the same review and the same steps.

## Write a good `why`

`why` is Markdown. LaTeX in `$...$` is allowed. Use these headings:

- **Problem**: what is wrong, and where (file, function, input).
- **Evidence**: how you know. For example a failing test, an error message,
  or a measurement.
- **Fix logic**: why this change removes the problem.
- **Test**: the command you ran and its result.
- **Tradeoffs**: what the change costs, what it does not fix, and the other
  options that you did not use.

## Output of `diffdesk reviews`

A JSON list with one object for each subject:

| Field | Meaning |
| --- | --- |
| `id`, `package`, `title` | The subject. |
| `status` | `pending`, `accepted`, `rejected` or `change` (the last verdict). |
| `agent_state` | `waiting`, `sent`, `answered` or `null`. See "Agent state". |
| `verdict`, `comment`, `at` | The last review record: `accept`, `reject` or `change`, the comment, and the time. `null` if there is no record. |
| `history_count` | Number of review records for the subject. |
| `sent_at` | Time the person last copied the review for an agent or ran an agent for it, or `null`. |
| `answered_by` | IDs of the subjects that list this subject in `answers`. |
| `repo`, `base`, `head` | Work tree, old-side and new-side commit of the subject. |
| `edits` | `[{path, edit_file}]`: the file path in the repository and the absolute path of the saved edit. |
| `line_comments` | `[{path, side, line, line_text, commit, text, at}]`: comments on single lines. See "Line comments". |

Filters: `--waiting`, `--status` (repeatable), `--package`, `--id`.
`--format text` prints a short table for people.

## Agent state

`agent_state` tells whether you still have to act on the review:

- `waiting`: the verdict is `change` or `reject`, or the subject has line
  comments and no verdict, and no subject answers it yet.
- `sent`: waiting, and the person copied the review for an agent or ran an
  agent for it, and the verdict and line comments have not changed since.
- `answered`: a subject written after the last verdict and the last line
  comment lists it in `answers`.
- `null`: nothing to do, for example after the verdict `accept`.

`--waiting` keeps the subjects in state `waiting` or `sent`. A new verdict or
line comment after your answer makes the subject wait again.

## Edits

An edit file holds the full new content of one file, as the person changed it.
It is not a patch. To see what the person changed, compare it with the version
of that file at the subject's `head`:

    git -C REPO show SHA:PATH > head-version
    git diff --no-index head-version EDIT_FILE

Here `SHA` is the `head` value of the subject, `PATH` is `path`, and
`EDIT_FILE` is `edit_file`.

## Line comments

A line comment is about one line of one file, on the old side (`side` is
`base`) or the new side (`side` is `head`) of the diff:

| Field | Meaning |
| --- | --- |
| `path` | File path in the repository. |
| `side` | `base` (old side) or `head` (new side). |
| `line` | Line number in the file at `commit`, starting at 1. |
| `line_text` | The text of that line at `commit`, without the line break. |
| `commit` | Full commit ID of that side. |
| `text` | The comment. |
| `at` | Time the comment was written or last changed (ISO 8601). |

To act on a line comment:

1. Open `path` at `line`. If you changed the file after `commit`, the line can
   have moved: search for `line_text` near `line`.
2. Do what `text` asks. A comment on a `base` line is about the old code, for
   example code that the change removed.
3. Name the line comments that you acted on in `why` of the new subject.

## Review root

    REVIEW_ROOT/
      diffdesk.toml                  settings; marks the folder as the review root
      subjects/<package>/<ID>.json   subjects (written by diffdesk add)
      reviews.json                   verdicts, oldest first (written by the browser)
      line-comments.json             line comments (written by the browser)
      sent.json                      when the person copied or ran each review for an agent
      edits/<package>/<ID>/<path>    edited files (written by the browser)
      .diffdesk-cache/               cache, safe to delete

## Subject fields

Only `id` and `title` are required. `diffdesk validate REVIEW_ROOT` checks
every subject file.

| Field | Meaning |
| --- | --- |
| `id` | Letters, digits, `.`, `_`, `-`. Starts with a letter or digit. No `..`. Unique inside its package. |
| `title` | One-line title. |
| `package` | Same rules as `id`. Default: the folder below `subjects/`. |
| `priority`, `origin`, `recommended` | For example `P1`; `new`; `accept`, `reject` or `user-decision`. |
| `summary` | One sentence: what is wrong and what the change does. |
| `why` | Markdown with the reasons. |
| `repo` | Absolute path of the git work tree. |
| `base`, `head` | Old and new side of the diff (commit IDs). |
| `files` | Paths to review, relative to `repo`. Empty: every changed file. |
| `tests` | Test command and result. |
| `decisions`, `refs`, `tags`, `depends_on` | Lists of strings: decision IDs, documents, labels, subject IDs. |
| `branch`, `order`, `senior_verdict` | Branch for the tree, position in the branch, verdict of a second reviewer. |
| `answers`, `answered_at` | Older subjects whose review this subject answers (`ID` in the same package, or `PACKAGE/ID`), and the time of the answer (set by `diffdesk add --answers`). |

Other fields are kept and shown in a "More" table.
