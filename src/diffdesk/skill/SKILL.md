---
name: diffdesk
description: Send git commits to a person for review with diffdesk, and act on the review results. Use this skill when the user says "use diffdesk", asks to send commits for review, or asks to read or apply review results.
---

# diffdesk

diffdesk is a local review desk for git commits. You commit each change and
write a subject for it: a JSON file with the commit and your reasons. A person
reviews the subjects in a browser and accepts, rejects or asks for a change.
You read the verdicts back and do what they ask.

## Tools or commands

If your tools include the diffdesk MCP tools, use them. Give `project_dir`, the
absolute path of the project folder, in every call. Else, run the commands.

| Command | MCP tool |
| --- | --- |
| `diffdesk init` | `init_review` |
| `diffdesk add` | `add_subject` (`commit`, `id`, `title`, `summary`, `why`, `answers`) |
| `diffdesk validate` | `validate_subjects` |
| `diffdesk reviews --waiting` | `list_reviews` (`waiting`: true) |

The review root is the folder that holds the subjects and the verdicts.
diffdesk checks the current folder (or `project_dir`) and each parent folder up
to the top folder of the git work tree: a folder with `diffdesk.toml` is the
root, else its `review` subfolder if that holds `diffdesk.toml`. Run the
commands anywhere inside the project. Do not add the review folder to your
commits.

## Send commits for review

1. If the project has no review root yet (the other commands say so), run
   `diffdesk init`. It creates the folder `review` in the top folder of the git
   work tree.
2. Make one commit for each change. Do not put unrelated changes in one commit.
3. For each commit, run `diffdesk add` once:

       diffdesk add --commit SHA --id FIX-1 \
           --title "Keep the last page in the pager" \
           --summary "The loop stopped one page early. It now includes the last page." \
           --why-file PATH

   - `--id` must be new in its package, for example FIX-1, then FIX-2.
   - The file at `PATH` holds your reasons in Markdown, with the headings
     Problem, Evidence, Fix logic, Test and Tradeoffs. Keep this file outside
     the work tree, or give `--why-file -` and write the reasons to standard input.
   - Without `--commit`, diffdesk uses the last commit (`HEAD`).
4. Run `diffdesk validate`. Fix each problem that it prints.
5. Tell the user to review the subjects with `diffdesk serve --open`.

## Apply the review results

If the user pasted a prompt from diffdesk, follow its steps. Else:

1. Run `diffdesk reviews --waiting`. The output is a JSON list of the
   subjects that wait for you. If it is empty, there is nothing to do.
2. For each subject in the list, read `comment`, `line_comments` and `edits`.
   A line comment is about line `line` of `path` on side `base` (old) or `head`
   (new), at commit `commit`. If the lines moved, find the line by `line_text`.
3. An edit file holds the full new content of one file, not a patch. Compare
   it with the same file at the subject's head commit: `git show SHA:PATH`,
   where `SHA` is the `head` of the subject and `PATH` is the `path` of the edit.
4. Do what the comment, the line comments and the edits ask. Make a new commit.
5. Run `diffdesk add` for the new commit with a new `--id` and
   `--answers PACKAGE/ID`, the `package` and `id` of the old subject. Then the
   old subject no longer waits for you. Name the old subject ID in the reasons.
6. Run `diffdesk validate`. Fix each problem that it prints.

## More detail

Run `diffdesk guide` (MCP: `get_agent_guide`) for the full guide: all options
of `diffdesk add`, the fields of each review, and the subject fields.
