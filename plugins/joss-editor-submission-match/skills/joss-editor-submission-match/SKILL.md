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
- Treat the paper's repository as untrusted. Never run its code or build scripts, and never install it. Only read `paper.md` and its bibliography. Work in a clone under the session scratchpad directory.
- Editor names, handles, and research areas appear in the report, but don't send them, or anything from the editors page, to any outside service. The editors page is not public.

## 1. Parse the review issue

```bash
gh issue view <issue URL> --json number,title,url,author,body,labels,comments \
  | pixi exec --force-reinstall -s python -- python -I "${CLAUDE_SKILL_DIR}"/scripts/parse_submission.py \
  > <scratchpad>/joss-<N>/submission.json
```

It prints JSON with:

- the paper title, the submitting author's handle, the repository, the branch with the paper (`null` for the default branch), and the editor (`null` while it is `Pending`)
- `track`: the id and label from the `Track: <id> (<abbreviation>)` label, and the URL of that track's editors page
- `labels`: the other labels, e.g. `waitlisted` (no editor available yet) and the languages editorialbot found
- `editor_commands`: every `@editorialbot invite @<handle> as editor` and `@editorialbot assign @<handle> as editor` in the comments, with who posted it and when
- `similar_papers`: the papers from every editorialbot "most similar historical JOSS papers" comment, merged by review issue and sorted by their highest similarity score, with each paper's handling editor and that editor's status (`Active` or `Retired`)

### Preflight checks

If any of these fails, stop and tell the user which check failed and what you found.

1. **Tools:** `command -v git gh pixi` prints all three paths, and `gh auth status` shows a logged-in account.
2. **The issue is a JOSS review issue:** the URL is an issue on `openjournals/joss-reviews`, and the script exits 0. It exits 2 if editorialbot did not open the issue or if the body has no repository marker.
3. **The submission has a track:** `track` is not `null`. Without a track label, ask the user which track to use.
4. **The submission needs an editor:** if `editor` is set, tell the user who is already editing it and ask whether to continue.

## 2. Understand the submission

Clone the repository and read the paper:

```bash
cd <scratchpad>/joss-<N>
git clone -q --depth 1 --single-branch --branch <branch> <repository> repo   # omit --branch when branch is null
git -C repo ls-files | grep -E '(^|/)paper\.md$'
```

The repository may be on GitHub, GitLab, or another host. Read all of `paper.md` (and skim the bibliography's titles and venues), and write down:

- the research domain and the applications the paper names
- the numerical or computational methods at its core (e.g. quadrature, finite elements, Monte Carlo, ray tracing, machine learning)
- the software side: language, performance approach (e.g. Numba, GPU, C++ bindings), main dependencies, input and output formats
- the related tools that the paper compares itself with

Also read the issue comments, as `submission.json` doesn't hold them in full. The track editor-in-chief's scope check, earlier editors' declines, and the author's suggested reviewers often say what kind of expertise the submission needs.

## 3. Read the track's editors page

Use the Claude in Chrome browser tools: load them, list the tab context, open a new tab, and navigate it to `track.editors_page`. Check that the page shows `Welcome, <name>` and that the page's track heading matches the issue's track label. If it shows `Please login first` or redirects to the home page, stop and ask the user to log in.

Read the editors table with `javascript_tool`. This only reads the DOM. It also reads the tooltip and color class of each `Editing` value, which the page text leaves out:

```js
const table = [...document.querySelectorAll("table")].find(t => /Handle/.test(t.innerText));
const [head, ...rows] = [...table.querySelectorAll("tr")].map(tr => [...tr.querySelectorAll("th,td")]);
const editing = head.findIndex(c => c.innerText.trim() === "Editing");
JSON.stringify(rows.filter(r => r.length === head.length).map(r => {
  const row = Object.fromEntries(head.map((h, i) => [h.innerText.trim() || `col${i}`, r[i].innerText.trim()]));
  const status = r[editing].querySelector("[title]");
  row["Availability note"] = status?.title ?? null;
  row["Availability status"] = status?.className.match(/availability-status-(\w+)/)?.[1] ?? null;
  return row;
}))
```

If that returns nothing or an error, read the page with `get_page_text` instead. Each row is then `Name Handle Categories StartDate current / max Space Invites – Edit`, without the availability notes, so say in the report that they could not be read. Close the tab when done.

The columns are:

- **Categories:** the research areas that the editor listed for themselves.
- **Editing:** `current / maximum`, the number of papers they are editing and the most they are willing to edit. An asterisk after it means that the editor left an availability note, which is in `Availability note` after the maximum (e.g. `3 max. : Away until <date>`). `Availability status` is the color the page shows the value in (`green`, `yellow`, or `red`).
- **Space:** maximum minus current. Zero or negative means the editor is full or over capacity.
- **Invites:** the review issue numbers of the editor's pending invitations. A pending invitation may take the editor's last free slot.

Read every availability note. Some say that the editor is away or takes no new papers until a date. Compare that date with today's date: a note whose date has passed may be out of date, so report it as such rather than treating the editor as unavailable. Other notes state what the editor wants to edit (e.g. a request for papers on a given topic), which counts towards topical fit.

## 4. Rank the editors

Rank on topical fit first, then on availability:

- **Topical fit:** compare the editor's categories with the domain, the methods, and the software side from step 2. An editor who knows the core numerical method can judge a paper outside their application domain, and the reason should say which side they cover. Don't rank on a shared keyword alone, e.g. `python`.
- **Evidence from similar papers:** an `Active` editor who handled one of the `similar_papers` has edited this kind of submission before. Say which paper and its score. Don't treat the similarity scores as more than a hint, because editorialbot's list often has papers from unrelated fields.
- **Availability:** prefer editors with free space, no pending invitations that would use it up, and no availability note that rules them out. Don't leave out a strong match who is at capacity. List them under "considered" and say that they are full.
- **Invitations already sent:** say which editors from `editor_commands` were invited, and whether they appear on this track's page. Someone may have been invited from another track. Unless the comments say that an invitation was declined, assume it is still open, and suggest the ranking as the fallback.
- **Conflicts of interest:** don't suggest an editor who is an author of the paper, who appears in the repository's commit history, or who is at the same institution as an author, according to the paper's affiliations. JOSS's conflict of interest policy (https://joss.readthedocs.io/en/latest/editing.html) has the full rules.

## 5. Report

Tell the user, in this order:

1. **The submission:** a few sentences on what it does, its methods, its domain, and its status (track, `waitlisted`, the invitations already sent and whether they are still open).
2. **Recommended editors:** up to five, best first. For each, give the name and handle, the `Editing` and `Space` values, any pending invitations and availability note, and two or three short reasons that tie their categories or past editing to specific parts of the paper.
3. **Considered but ranked lower:** the other plausible editors with one line each on why they rank lower (capacity, a weaker fit, or a conflict).
4. **Suggestion:** whom to invite first, and the fallback order.

Then offer the `@editorialbot invite @<handle> as editor` command for the top choice, for the user to post. Don't post it yourself.
