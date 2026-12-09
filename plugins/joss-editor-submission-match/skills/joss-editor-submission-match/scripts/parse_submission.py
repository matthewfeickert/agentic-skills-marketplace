"""Extract what an editor match needs from a JOSS review issue.

Reads the JSON printed by
`gh issue view <url> --json number,title,url,author,body,labels,comments`
on stdin and prints JSON with:

* the submission metadata that editorialbot records in the issue body
  (repository, branch, submitting author, editor), read from between its
  `<!--name-->...<!--end-name-->` markers
* the track, from the `Track: <id> (<abbreviation>)` label. The id is the
  `track_id` of the editors page, https://joss.theoj.org/editors?track_id=<id>
* the other labels (e.g. `waitlisted`, and the languages editorialbot found)
* every editor invitation (`@editorialbot invite @<handle> as editor`) and
  assignment (`@editorialbot assign @<handle> as editor`) in the comments
* the papers from every editorialbot "most similar historical JOSS papers"
  comment, merged by review issue and sorted by their highest score

Exit codes: 0 on success, 2 if the issue is not an editorialbot review issue.
"""

import json
import re
import sys

EDITORIALBOT = "editorialbot"
# Issue titles are "[REVIEW]: <paper title>" or "[PRE REVIEW]: <paper title>"
TITLE_PREFIX = re.compile(r"^\s*\[(?:PRE[ -]?)?REVIEW\]:\s*", re.IGNORECASE)
TRACK_LABEL = re.compile(r"^Track:\s*(\d+)\s*\((.+)\)\s*$")
EDITOR_COMMAND = re.compile(r"^\s*@editorialbot\s+(invite|assign)\s+@([A-Za-z0-9-]+)\s+as\s+editor\b", re.MULTILINE | re.IGNORECASE)
# One entry of a "most similar historical JOSS papers" comment:
#   [Title](https://github.com/openjournals/joss-reviews/issues/6384)
#   Submitting author: ```@handle```
#   Handling editor: ```@handle (Active)```
#   Reviewers: ```@handle, @handle```
#   Similarity score: 0.7401
SIMILAR_PAPER = re.compile(
    r"^\[(?P<title>.+)\]\((?P<url>https://github\.com/openjournals/joss-reviews/issues/\d+)\)\s*\n"
    r"Submitting author:\s*`*@?(?P<author>[^`\n]*?)`*\s*\n"
    r"Handling editor:\s*`*@?(?P<editor>[^`\s]*)\s*(?:\((?P<status>[^)]*)\))?`*\s*\n"
    r"Reviewers:\s*`*(?P<reviewers>[^`\n]*)`*\s*\n"
    r"Similarity score:\s*(?P<score>[0-9.]+)",
    re.MULTILINE,
)


def marker(body, name):
    """Return the text between <!--name--> and <!--end-name-->, without HTML tags, or None."""
    match = re.search(rf"<!--{name}-->(.*?)<!--end-{name}-->", body, re.DOTALL)
    return re.sub(r"<[^>]+>", "", match.group(1)).strip() if match else None


def handles(text):
    """Return the GitHub handles in a text, without the leading @."""
    return re.findall(r"@([A-Za-z0-9-]+)", text or "")


def similar_papers(comments):
    """Merge the papers of every editorialbot similarity comment, keyed by review issue URL."""
    papers = {}
    for comment in comments:
        if comment["author"]["login"] != EDITORIALBOT or "most similar historical JOSS papers" not in comment["body"]:
            continue
        for match in SIMILAR_PAPER.finditer(comment["body"]):
            score = float(match["score"])
            paper = papers.setdefault(
                match["url"],
                {
                    "title": match["title"],
                    "review_issue": match["url"],
                    "submitting_author": match["author"].lstrip("@") or None,
                    "handling_editor": match["editor"] or None,
                    "handling_editor_status": match["status"],
                    "reviewers": handles(match["reviewers"]),
                    "max_score": score,
                    "times_listed": 0,
                },
            )
            paper["max_score"] = max(paper["max_score"], score)
            paper["times_listed"] += 1
    return sorted(papers.values(), key=lambda paper: paper["max_score"], reverse=True)


def editor_commands(comments):
    """Return every editor invitation or assignment command, in comment order."""
    return [
        {"action": action.lower(), "editor": handle, "by": comment["author"]["login"], "created_at": comment["createdAt"]}
        for comment in comments
        for action, handle in EDITOR_COMMAND.findall(comment["body"])
    ]


def main():
    issue = json.load(sys.stdin)
    body = issue["body"]

    author = issue["author"]["login"]
    if author != EDITORIALBOT:
        print(f"ERROR: issue was opened by {author!r}, not {EDITORIALBOT!r}", file=sys.stderr)
        sys.exit(2)
    repository = marker(body, "target-repository")
    if not repository:
        print("ERROR: no <!--target-repository--> marker in the issue body", file=sys.stderr)
        sys.exit(2)

    labels = [label["name"] for label in issue["labels"]]
    track = None
    for label in labels:
        if match := TRACK_LABEL.match(label):
            track = {"id": int(match[1]), "label": label, "editors_page": f"https://joss.theoj.org/editors?track_id={match[1]}"}

    editor = (handles(marker(body, "editor")) or [None])[0]
    comments = issue["comments"]
    result = {
        "issue_number": issue["number"],
        "issue_url": issue["url"],
        "title": TITLE_PREFIX.sub("", issue["title"]).strip(),
        "submitting_author_handle": (handles(marker(body, "author-handle")) or [None])[0],
        "repository": repository.removesuffix(".git").rstrip("/"),
        # An empty branch means the paper is on the default branch
        "branch": marker(body, "branch") or None,
        # None while the editor is "Pending"
        "editor": editor,
        "track": track,
        "labels": [label for label in labels if not TRACK_LABEL.match(label)],
        "editor_commands": editor_commands(comments),
        "similar_papers": similar_papers(comments),
    }
    json.dump(result, sys.stdout, indent=2, ensure_ascii=False)
    print()


if __name__ == "__main__":
    main()
