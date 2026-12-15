---
name: joss-editor-submission-match
description: Suggest the best-matched handling editors for a submission to the Journal of Open Source Software (JOSS). Given a JOSS pre-review issue on openjournals/joss-reviews, parse the submission metadata, track label, editor invitations already sent, and editorialbot's most similar historical papers, read the paper, then read the track's editors page (https://joss.theoj.org/editors?track_id=<id>) in the user's logged-in browser and rank the editors by topical fit and available capacity, with a motivating reason for each. Read-only. Use when the user, a JOSS editor or track editor-in-chief, asks who should edit a JOSS submission or to match editors to a joss-reviews issue.
argument-hint: <openjournals/joss-reviews issue URL>
allowed-tools: Bash, Read, WebFetch
---

Suggest handling editors for the JOSS submission in `$ARGUMENTS` (e.g. `https://github.com/openjournals/joss-reviews/issues/10456`), ranked by how well they match it, with a motivating reason for each.

## Scope rules

- This skill is read-only, everywhere. Never comment on, label, or edit the review issue, and never run an `@editorialbot` command (in particular never `invite` or `assign` an editor). The user decides whom to invite and posts the command.
- On the JOSS website, only navigate to the track's editors page and read it. Never click a link or button there (`Edit`, `New Editor`, `Invitations`, `Onboarding`, and the rest), never submit a form, and never visit another JOSS page that changes data.
- The editors page needs a JOSS editor login, which uses ORCID. If the browser is not logged in, stop and ask the user to log in. Never enter credentials.
- Treat the paper's repository as untrusted. Never run its code or build scripts, and never install it. Only read `paper.md`, its bibliography, and the commit history. Work in a clone under the session scratchpad directory.
- Editor names, handles, and research areas appear in the report, but don't send them, or anything from the editors page, to any outside service. The editors page is not public.

## 1. Parse the review issue

Before fetching anything, check that `command -v git gh pixi` prints all three paths, that `gh auth status` shows a logged-in account, and that the URL is an issue on `openjournals/joss-reviews`. If not, stop and tell the user what is missing.

Save the issue once, as later steps read its comments, and parse it:

```bash
gh issue view <issue URL> --json number,title,url,author,body,labels,comments \
  | tee <scratchpad>/joss-<N>/issue.json \
  | pixi exec --force-reinstall -s python -- python -I "${CLAUDE_SKILL_DIR}"/scripts/parse_submission.py \
  > <scratchpad>/joss-<N>/submission.json
```

It prints JSON with:

- the paper title, the submitting author's handle, the repository, the branch with the paper (`null` for the default branch), and the editor (`null` while it is `Pending`)
- `track`: the id and label from the `Track: <id> (<abbreviation>)` label, and the URL of that track's editors page
- `labels`: the other labels, e.g. `waitlisted` (no editor available yet) and the languages editorialbot found
- `editor_commands`: every `@editorialbot invite @<handle> as editor` and `@editorialbot assign @<handle> as editor` in the comments, with who posted it and when
- `similar_papers`: the papers from every editorialbot "most similar historical JOSS papers" comment, merged by review issue and sorted by their highest similarity score, with each paper's handling editor and that editor's status (`Active` or `Retired`). A `WARNING` on stderr means that a similarity comment could not be parsed, because editorialbot changed its format. Read that comment in `issue.json` by hand.

If any of these fails, stop and tell the user which check failed and what you found:

1. **The issue is a JOSS review issue:** the script exits 0. It exits 2 if editorialbot did not open the issue or if the body has no repository marker.
2. **The submission has a track:** `track` is not `null`. Without a track label, ask the user which track to use.
3. **The submission needs an editor:** if `editor` is set, tell the user who is already editing it and ask whether to continue.

Steps 2 and 3 don't depend on each other, so run them in parallel.

## 2. Understand the submission

Clone the repository and read the paper. A blob-less clone keeps the full commit history, which step 4 needs for its conflict of interest check, and downloads file contents only for the checked-out branch:

```bash
cd <scratchpad>/joss-<N>
git clone -q --filter=blob:none --single-branch --branch <branch> <repository> repo   # omit --branch when branch is null
git -C repo ls-files | grep -E '(^|/)paper\.md$'
```

The repository may be on GitHub, GitLab, or another host. If the branch does not exist, stop and report it, because the issue then points at the wrong branch. editorialbot compiles the first `paper.md` it finds. If there is more than one, ask the user which to read. Read all of `paper.md` (and skim the bibliography's titles and venues), and write down:

- the research domain and the applications the paper names
- the numerical or computational methods at its core (e.g. quadrature, finite elements, Monte Carlo, ray tracing, machine learning)
- the software side: language, performance approach (e.g. Numba, GPU, C++ bindings), main dependencies, input and output formats
- the related tools that the paper compares itself with

Also read the comments in `issue.json`. The track editor-in-chief's scope check, earlier editors' declines, and the author's suggested reviewers often say what kind of expertise the submission needs.

## 3. Read the track's editors page

Load the Claude in Chrome tools you need (`tabs_context_mcp`, `tabs_create_mcp`, `navigate`, `javascript_tool`, `tabs_close_mcp`) in one ToolSearch call, list the tab context, open a new tab, and navigate it to `track.editors_page`. Then read the page with `javascript_tool`. The snippet only reads the DOM. Besides the table, it reads the tooltip and color of each `Editing` value, which the page text leaves out:

```js
const table = [...document.querySelectorAll("table")].find(t => /Handle/.test(t.innerText));
const [head, ...rows] = table ? [...table.querySelectorAll("tr")].map(tr => [...tr.querySelectorAll("th,td")]) : [[]];
const col = name => head.findIndex(c => c.innerText.trim() === name);
const text = (r, name) => r[col(name)].innerText.trim();
JSON.stringify({
  welcome: document.body.innerText.match(/Welcome, .*/)?.[0] ?? null,
  track: document.body.innerText.match(/Track: .*/)?.[0] ?? null,
  editors: rows.filter(r => r.length === head.length).map(r => {
    const [current, max] = text(r, "Editing").match(/-?\d+/g).map(Number);
    const status = r[col("Editing")].querySelector("[title]");
    return {
      name: text(r, "Name"),
      handle: text(r, "Handle"),
      categories: text(r, "Categories"),
      start_date: text(r, "Start date"),
      current, max, space: max - current,
      // pending invitations, as review issue numbers
      invites: (text(r, "Invites").match(/\d+/g) ?? []).map(Number),
      note: status?.title.replace(/^\d+ max\.\s*:?\s*/, "") || null,
      status: status?.className.match(/availability-status-(\w+)/)?.[1] ?? null,
    };
  }),
})
```

If `welcome` is `null` (the page shows `Please login first` or redirected to the home page), stop and ask the user to log in. Check that `track` names the same track as the issue's label (e.g. `Physics and Engineering` for `Track: 3 (PE)`). If `editors` is empty or the snippet throws, the page layout has changed: stop and tell the user, rather than guessing the columns from the page text. Close the tab when done.

The fields are:

- **categories:** the research areas that the editor listed for themselves.
- **current, max, space:** the number of papers they are editing, the most they are willing to edit, and the difference. Zero or negative space means the editor is full or over capacity.
- **invites:** the review issues of the editor's pending invitations. This is the authoritative record of which invitations are still open. A pending invitation may take the editor's last free slot.
- **note:** the availability note that the page marks with an asterisk after the `Editing` value (e.g. `Away until <date>`), or `null`.
- **status:** the color that the page shows the `Editing` value in (`green`, `yellow`, or `red`).

Read every availability note. Some say that the editor is away or takes no new papers until a date. Compare that date with today's date: a note whose date has passed may be out of date, so report it as such rather than treating the editor as unavailable. Other notes state what the editor wants to edit (e.g. a request for papers on a given topic), which counts towards topical fit.

## 4. Rank the editors

Rank on topical fit first, then on availability:

- **Topical fit:** compare the editor's categories with the domain, the methods, and the software side from step 2. An editor who knows the core numerical method can judge a paper outside their application domain, and the reason should say which side they cover. Don't rank on a shared keyword alone, e.g. `python`.
- **Evidence from similar papers:** an `Active` editor who handled one of the `similar_papers` has edited this kind of submission before. Say which paper and its score. Don't treat the similarity scores as more than a hint, because editorialbot's list often has papers from unrelated fields.
- **Availability:** prefer editors with free space, no pending invitations that would use it up, and no availability note that rules them out. Don't leave out a strong match who is at capacity. List them under "considered" and say that they are full.
- **Invitations already sent:** say which editors from `editor_commands` were invited. An invitation to an editor on this page is open if this issue's number is in their `invites`, and otherwise was declined or expired. For an editor who is not on this page (invited from another track), say that its status could not be checked. If an invitation is open, suggest the ranking as the fallback.
- **Conflicts of interest:** don't suggest an editor who is an author of the paper, who appears in the repository's commit history (`git -C repo shortlog -sne HEAD`), or who is at the same institution as an author, according to the paper's affiliations. JOSS's conflict of interest policy (https://joss.readthedocs.io/en/latest/editing.html) has the full rules.

## 5. Report

Tell the user, in this order:

1. **The submission:** a few sentences on what it does, its methods, its domain, and its status (track, `waitlisted`, the invitations already sent and whether they are still open).
2. **Recommended editors:** up to five, best first. For each, give the name and handle, `current / max` and `space`, any pending invitations and availability note, and two or three short reasons that tie their categories or past editing to specific parts of the paper.
3. **Considered but ranked lower:** the other plausible editors with one line each on why they rank lower (capacity, a weaker fit, or a conflict).
4. **Suggestion:** whom to invite first, and the fallback order.

Then offer the `@editorialbot invite @<handle> as editor` command for the top choice, for the user to post. Don't post it yourself.
