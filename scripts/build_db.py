"""Build a SQLite database from the raw K12-KGraph and K12-Bench files."""

import argparse
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile

from huggingface_hub import snapshot_download


ROOT = Path(__file__).resolve().parents[1]
CACHE_DIR = ROOT / ".cache" / "huggingface"
DATABASE = ROOT / "data" / "grade8.db"
REPO_ID = "lhpku20010120/K12-KGraph"
REVISION = "d8522c2b336ee435aa51daa39ca0dd736f56fa53"
SUBJECT_NAMES = {"math": "数学", "physics": "物理", "biology": "生物"}
BOOK_SUBJECTS = {
    f"{subject}_8{term}_rjb": subject
    for subject in SUBJECT_NAMES
    for term in ("a", "b")
}
NODES_FILE = "K12-KGraph/global_KG/nodes.json"
EDGES_FILE = "K12-KGraph/global_KG/edges.json"
DETAIL_FILES = tuple(f"K12-KGraph/subject_specific_KG/{subject}.json" for subject in SUBJECT_NAMES)
BENCH_FILES = tuple(
    f"K12-Bench/{name}.jsonl"
    for name in (
        "ground_subtask1", "ground_subtask2",
        "evidence_subtask1", "evidence_subtask2",
        "locate_subtask1", "locate_subtask2", "neighbor",
        "prereq_subtask1", "prereq_subtask2",
    )
)
SOURCE_FILES = (NODES_FILE, EDGES_FILE, *DETAIL_FILES, *BENCH_FILES)
# Consume valid escapes in pairs so an already escaped backslash stays intact.
JSON_BACKSLASH = re.compile(r'\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4})|(?P<invalid>\\)')

SCHEMA = """
CREATE TABLE metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE books (
    id TEXT PRIMARY KEY,
    subject TEXT NOT NULL
);

CREATE TABLE nodes (
    id TEXT PRIMARY KEY,
    book_id TEXT REFERENCES books(id),
    kind TEXT NOT NULL CHECK (kind IN (
        'Book', 'Chapter', 'Section', 'Concept', 'Skill', 'Experiment', 'Exercise'
    )),
    name TEXT NOT NULL,
    CHECK (book_id IS NOT NULL OR kind = 'Concept')
);
CREATE INDEX nodes_book_kind ON nodes (book_id, kind);

CREATE TABLE edges (
    source_id TEXT NOT NULL REFERENCES nodes(id),
    target_id TEXT NOT NULL REFERENCES nodes(id),
    relation TEXT NOT NULL,
    PRIMARY KEY (source_id, relation, target_id)
) WITHOUT ROWID;
CREATE INDEX edges_target_relation ON edges (target_id, relation);

CREATE TABLE node_details (
    node_id TEXT PRIMARY KEY REFERENCES nodes(id),
    source_file TEXT NOT NULL,
    properties_json TEXT NOT NULL CHECK (json_valid(properties_json))
);

CREATE TABLE edge_evidence (
    source_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    relation TEXT NOT NULL,
    source_file TEXT NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (source_id, relation, target_id, text),
    FOREIGN KEY (source_id, relation, target_id)
        REFERENCES edges (source_id, relation, target_id)
);
CREATE INDEX edge_evidence_target ON edge_evidence (target_id, relation);

CREATE TABLE concept_locations (
    node_id TEXT NOT NULL REFERENCES nodes(id),
    book_id TEXT NOT NULL,
    book_name TEXT NOT NULL,
    chapter_id TEXT NOT NULL,
    chapter_name TEXT NOT NULL,
    section_id TEXT NOT NULL,
    section_name TEXT NOT NULL,
    PRIMARY KEY (node_id, section_id)
) WITHOUT ROWID;

CREATE TABLE bench_questions (
    id INTEGER PRIMARY KEY,
    upstream_id TEXT NOT NULL,
    anchor_id TEXT NOT NULL REFERENCES nodes(id),
    task TEXT NOT NULL,
    subtask TEXT,
    prompt TEXT NOT NULL,
    source_file TEXT NOT NULL,
    source_line INTEGER NOT NULL CHECK (source_line > 0),
    UNIQUE (source_file, source_line)
);
CREATE INDEX bench_questions_anchor ON bench_questions (anchor_id);
CREATE INDEX bench_questions_upstream ON bench_questions (upstream_id);

CREATE TABLE bench_options (
    question_id INTEGER NOT NULL REFERENCES bench_questions(id),
    option_key TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position > 0),
    text TEXT NOT NULL,
    is_correct INTEGER NOT NULL CHECK (is_correct IN (0, 1)),
    PRIMARY KEY (question_id, option_key),
    UNIQUE (question_id, position)
) WITHOUT ROWID;
"""


def read_graph(snapshot):
    with (snapshot / NODES_FILE).open(encoding="utf-8") as file:
        nodes = {node["id"]: node for node in json.load(file)}
    with (snapshot / EDGES_FILE).open(encoding="utf-8") as file:
        edges = [
            (edge["source"], edge["target"], edge["type"]) for edge in json.load(file)
        ]

    for book_id in BOOK_SUBJECTS:
        if nodes.get(book_id, {}).get("label") != "Book":
            raise ValueError(f"Missing Book node: {book_id}")

    # In the source data each textbook node has its book ID as a prefix.
    grade8_books = {
        node_id: book_id
        for node_id in nodes
        for book_id in BOOK_SUBJECTS
        if node_id == book_id or node_id.startswith(book_id + "_")
    }
    prerequisites = {
        source
        for source, target, relation in edges
        if relation == "prerequisites_for"
        and target in grade8_books
        and source not in grade8_books
        and nodes[target]["label"] == "Concept"
        and nodes[source]["label"] == "Concept"
    }
    retained = grade8_books.keys() | prerequisites
    node_rows = [
        (node_id, grade8_books.get(node_id), node["label"], node["name"])
        for node_id, node in nodes.items()
        if node_id in retained
    ]
    edge_rows = [
        (source, target, relation)
        for source, target, relation in edges
        if source in retained and target in retained
    ]
    locations = read_concept_locations(nodes, edges, retained)
    return grade8_books, node_rows, edge_rows, locations


def read_concept_locations(nodes, edges, retained):
    """Keep textbook citations even when a cited section is outside grade eight."""
    parents = {source: target for source, target, relation in edges if relation == "is_part_of"}
    locations = []
    for source, section_id, relation in edges:
        if relation != "appears_in" or source not in retained or nodes[source]["label"] != "Concept":
            continue
        chapter_id = parents.get(section_id)
        book_id = parents.get(chapter_id)
        if book_id and nodes[book_id]["label"] == "Book":
            locations.append((
                source, book_id, nodes[book_id]["name"], chapter_id, nodes[chapter_id]["name"],
                section_id, nodes[section_id]["name"],
            ))
    return locations


def read_bench_file(path):
    with path.open(encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue
            try:
                try:
                    question = json.loads(line)
                except json.JSONDecodeError as error:
                    if not error.msg.startswith("Invalid \\escape"):
                        raise
                    # A few source rows contain literal LaTeX commands like \mathrm.
                    repaired = JSON_BACKSLASH.sub(
                        lambda match: r"\\" if match["invalid"] else match[0], line
                    )
                    question = json.loads(repaired)
            except json.JSONDecodeError as error:
                raise ValueError(f"{path.name}:{line_number}: {error.msg}") from error
            yield line_number, question


def import_details(db, snapshot, node_ids, edge_keys):
    for source_file in DETAIL_FILES:
        with (snapshot / source_file).open(encoding="utf-8") as file:
            graph = json.load(file)
        db.executemany(
            "INSERT INTO node_details VALUES (?, ?, ?)",
            (
                (node["id"], source_file, json.dumps(node["properties"], ensure_ascii=False))
                for node in graph["nodes"]
                if node["id"] in node_ids and node.get("properties")
            ),
        )
        evidence_rows = []
        for edge in graph["edges"]:
            key = (edge.get("source"), edge.get("target"), edge.get("type"))
            evidence = (edge.get("properties") or {}).get("evidence")
            if key in edge_keys and isinstance(evidence, str) and evidence.strip():
                evidence_rows.append((*key, source_file, evidence))
        db.executemany("INSERT OR IGNORE INTO edge_evidence VALUES (?, ?, ?, ?, ?)", evidence_rows)


def import_questions(db, snapshot, grade8_books):
    for source_file in BENCH_FILES:
        for line_number, question in read_bench_file(snapshot / source_file):
            upstream_id = question["id"]
            task, *subtasks, anchor_id = upstream_id.split("::")
            if anchor_id not in grade8_books:
                continue

            options = question["options"]
            answers = set(question["answer"])
            if not answers or not answers.issubset(options):
                raise ValueError(f"{source_file}:{line_number}: invalid answer keys")

            # Upstream IDs can repeat for distinct prompts or answer sets.
            cursor = db.execute(
                """
                INSERT INTO bench_questions (
                    upstream_id, anchor_id, task, subtask, prompt, source_file, source_line
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (upstream_id, anchor_id, task, "::".join(subtasks) or None,
                 question["question"], source_file, line_number),
            )
            db.executemany(
                "INSERT INTO bench_options VALUES (?, ?, ?, ?, ?)",
                (
                    (cursor.lastrowid, key, position, text, int(key in answers))
                    for position, (key, text) in enumerate(options.items(), start=1)
                ),
            )


def subject_totals(db):
    return db.execute(
        """
        WITH node_counts AS (
            SELECT b.subject,
                   COUNT(*) FILTER (WHERE n.kind = 'Chapter') AS chapters,
                   COUNT(*) FILTER (WHERE n.kind = 'Concept') AS concepts
            FROM books AS b JOIN nodes AS n ON n.book_id = b.id
            GROUP BY b.subject
        ), question_counts AS (
            SELECT b.subject, COUNT(*) AS questions
            FROM bench_questions AS q
            JOIN nodes AS n ON n.id = q.anchor_id
            JOIN books AS b ON b.id = n.book_id
            GROUP BY b.subject
        )
        SELECT nc.subject, nc.chapters, nc.concepts, COALESCE(qc.questions, 0)
        FROM node_counts AS nc LEFT JOIN question_counts AS qc USING (subject)
        """
    ).fetchall()


def build_database(snapshot):
    grade8_books, node_rows, edge_rows, locations = read_graph(snapshot)
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        dir=DATABASE.parent, prefix="grade8-", suffix=".db", delete=False
    ) as file:
        temporary_db = Path(file.name)

    try:
        with closing(sqlite3.connect(temporary_db)) as db:
            db.execute("PRAGMA foreign_keys = ON")
            db.executescript(SCHEMA)
            with db:
                db.executemany(
                    "INSERT INTO metadata VALUES (?, ?)",
                    (("dataset", REPO_ID), ("revision", REVISION)),
                )
                db.executemany("INSERT INTO books VALUES (?, ?)", BOOK_SUBJECTS.items())
                db.executemany("INSERT INTO nodes VALUES (?, ?, ?, ?)", node_rows)
                db.executemany("INSERT INTO edges VALUES (?, ?, ?)", edge_rows)
                db.executemany("INSERT INTO concept_locations VALUES (?, ?, ?, ?, ?, ?, ?)", locations)
                import_details(db, snapshot, {row[0] for row in node_rows}, set(edge_rows))
                import_questions(db, snapshot, grade8_books)

            if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise RuntimeError("SQLite foreign-key check failed")
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise RuntimeError("SQLite integrity check failed")
            totals = subject_totals(db)

        temporary_db.replace(DATABASE)
        return totals, len(node_rows), len(edge_rows), len(node_rows) - len(grade8_books)
    finally:
        temporary_db.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Use cached source files.")
    args = parser.parse_args()

    snapshot = Path(snapshot_download(
        repo_id=REPO_ID,
        repo_type="dataset",
        revision=REVISION,
        cache_dir=CACHE_DIR,
        allow_patterns=list(SOURCE_FILES),
        local_files_only=args.offline,
    ))
    missing = [
        filename for filename in SOURCE_FILES
        if not (snapshot / filename).is_file()
    ]
    if missing:
        parser.exit(1, "Missing source files in cache: " + ", ".join(missing) + "\n")

    totals, nodes, edges, external_concepts = build_database(snapshot)
    print(f"数据库 {DATABASE}")
    print(f"导入 {nodes:,} 个节点（含 {external_concepts:,} 个册外前置概念）和 {edges:,} 条关系。")
    by_subject = {
        subject: (chapters, concepts, questions)
        for subject, chapters, concepts, questions in totals
    }
    for subject, name in SUBJECT_NAMES.items():
        chapters, concepts, questions = by_subject[subject]
        print(f"{name}  章节 {chapters:,}  概念 {concepts:,}  K12-Bench 题目 {questions:,}")


if __name__ == "__main__":
    main()
