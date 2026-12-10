import json
import os
import re
import sqlite3
import unicodedata
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field


DATABASE = Path(__file__).resolve().parents[1] / "data" / "grade8.db"
SUBJECTS = {"math": "数学", "physics": "物理", "biology": "生物学"}
VOLUMES = {"8a": "八年级上册", "8b": "八年级下册"}
OPTION_MARKER = re.compile(r"(?<![\w\\])([A-D])[.．、]\s*")
OPTION_ANSWER = re.compile(r"^\s*([A-D](?:[\s、,，]*[A-D])*)(?=$|[\s（(。．.、])")
TRUE_FALSE = re.compile(r"^(正确|错误|对|错|√|×)(?=$|[。．.，,！!（(\s])")

# Every question follows its anchor's location. A chapter anchor applies to
# each section in that chapter. UNION keeps repeated membership from inflating counts.
SECTION_QUESTIONS = """
WITH anchor_sections(anchor_id, section_id) AS (
    SELECT e.source_id, e.target_id
    FROM edges AS e JOIN nodes AS s ON s.id = e.target_id AND s.kind = 'Section'
    WHERE e.relation = 'appears_in'
    UNION
    SELECT s.id, s.id FROM nodes AS s WHERE s.kind = 'Section'
    UNION
    SELECT c.id, s.id
    FROM edges AS e
    JOIN nodes AS s ON s.id = e.source_id AND s.kind = 'Section'
    JOIN nodes AS c ON c.id = e.target_id AND c.kind = 'Chapter'
    WHERE e.relation = 'is_part_of'
), section_questions(section_id, source, anchor_id, bench_id) AS (
    SELECT a.section_id, 'exercise', n.id, NULL
    FROM anchor_sections AS a JOIN nodes AS n ON n.id = a.anchor_id AND n.kind = 'Exercise'
    UNION ALL
    SELECT a.section_id, 'bench', q.anchor_id, q.id
    FROM anchor_sections AS a JOIN bench_questions AS q ON q.anchor_id = a.anchor_id
)
"""

app = FastAPI(title="八年级 STEM 练习 API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip() for origin in os.getenv("GRADE8_CORS_ORIGINS", "").split(",")
        if origin.strip()
    ],
    allow_origin_regex=r"https?://(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?",
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


def open_database():
    try:
        db = sqlite3.connect(f"{DATABASE.as_uri()}?mode=ro", uri=True, check_same_thread=False)
    except sqlite3.OperationalError as error:
        raise HTTPException(503, "题库不可用，请先运行 scripts/build_db.py。") from error
    with closing(db):
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        yield db


Database = Annotated[sqlite3.Connection, Depends(open_database)]
QuestionType = Literal["single_choice", "multiple_choice", "free_response"]


class QuizQuestion(BaseModel):
    id: str
    source: Literal["exercise", "bench"]
    type: QuestionType
    prompt: str
    options: dict[str, str]


class SectionQuiz(BaseModel):
    section_id: str
    questions: list[QuizQuestion]


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_id: str = Field(min_length=1, max_length=128)
    selected_options: list[str] | None = Field(default=None, max_length=20)
    response_text: str | None = Field(default=None, max_length=4000)


@dataclass
class Question:
    public: QuizQuestion
    anchor_id: str
    answer: tuple[str, ...] | str
    task: str | None = None
    subtask: str | None = None
    explanation: str | None = None


def require_section(db, section_id):
    row = db.execute(
        "SELECT id, name, book_id FROM nodes WHERE id = ? AND kind = 'Section'",
        (section_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "未找到该小节。")
    return dict(row)


@app.get("/api/catalog")
def catalog(db: Database):
    rows = db.execute(
        SECTION_QUESTIONS + """
        , totals AS (
            SELECT section_id, COUNT(*) AS total,
                   COUNT(*) FILTER (WHERE source = 'exercise') AS exercises,
                   COUNT(*) FILTER (WHERE source = 'bench') AS bench
            FROM section_questions GROUP BY section_id
        )
        SELECT b.id AS book_id, c.id AS chapter_id, c.name AS chapter_name,
               s.id AS section_id, s.name AS section_name,
               COALESCE(t.total, 0) AS total, COALESCE(t.exercises, 0) AS exercises,
               COALESCE(t.bench, 0) AS bench
        FROM books AS b
        LEFT JOIN edges AS cb ON cb.target_id = b.id AND cb.relation = 'is_part_of'
        LEFT JOIN nodes AS c ON c.id = cb.source_id AND c.kind = 'Chapter'
        LEFT JOIN edges AS sc ON sc.target_id = c.id AND sc.relation = 'is_part_of'
        LEFT JOIN nodes AS s ON s.id = sc.source_id AND s.kind = 'Section'
        LEFT JOIN totals AS t ON t.section_id = s.id
        ORDER BY b.id, LENGTH(c.id), c.id, LENGTH(s.id), s.id
        """
    )
    subjects = {key: {"id": key, "name": name, "books": []} for key, name in SUBJECTS.items()}
    for book_id, book_rows in groupby(rows, key=lambda row: row["book_id"]):
        chapter_rows = groupby(book_rows, key=lambda row: (row["chapter_id"], row["chapter_name"]))
        chapters = []
        for (chapter_id, chapter_name), section_rows in chapter_rows:
            if chapter_id is None:
                continue
            chapters.append({
                "id": chapter_id,
                "name": chapter_name,
                "sections": [
                    {
                        "id": row["section_id"],
                        "name": row["section_name"],
                        "question_count": row["total"],
                        "exercise_count": row["exercises"],
                        "bench_count": row["bench"],
                    }
                    for row in section_rows if row["section_id"] is not None
                ],
            })
        subject, volume, _ = book_id.split("_")
        subjects[subject]["books"].append({
            "id": book_id, "volume": volume, "name": VOLUMES[volume], "chapters": chapters,
        })
    return {"subjects": list(subjects.values())}


def text_list(value):
    if isinstance(value, str):
        return [value] if value else []
    return value or []


@app.get("/api/section/{section_id}")
def section(section_id: str, db: Database):
    section_info = require_section(db, section_id)
    rows = db.execute(
        """
        SELECT n.id, n.name, n.kind, d.properties_json
        FROM edges AS e JOIN nodes AS n ON n.id = e.source_id
        LEFT JOIN node_details AS d ON d.node_id = n.id
        WHERE e.target_id = ? AND e.relation = 'appears_in' AND n.kind IN ('Concept', 'Experiment')
        ORDER BY LENGTH(n.id), n.id
        """,
        (section_id,),
    )
    concepts, experiments = [], []
    for row in rows:
        card = {"id": row["id"], "name": row["name"]}
        properties = json.loads(row["properties_json"] or "{}")
        if row["kind"] == "Concept":
            concepts.append({
                **card, "definition": properties.get("definition"),
                "formula": properties.get("formula"), "examples": text_list(properties.get("examples")),
                "importance": properties.get("importance"),
            })
        else:
            experiments.append({
                **card, "equipment": text_list(properties.get("instrument")),
                "steps": text_list(properties.get("process")),
                "phenomena": properties.get("phenomena"), "conclusion": properties.get("conclusion"),
            })
    return {"section": section_info, "concepts": concepts, "experiments": experiments}


def make_choice(question_id, source, prompt, options, answers):
    return QuizQuestion(
        id=question_id, source=source, prompt=prompt, options=options,
        type="single_choice" if len(answers) == 1 else "multiple_choice",
    )


def read_exercise(row):
    properties = json.loads(row["properties_json"])
    question_id = "exercise:" + row["id"]
    prompt, answer = properties["stem"], properties["answer"]
    options = {}
    if properties["type"] == "判断题" and (match := TRUE_FALSE.match(answer)):
        options = {"T": "正确", "F": "错误"}
        answer = ("T" if match[1] in {"正确", "对", "√"} else "F",)
    elif "选择" in properties["type"]:
        markers = list(OPTION_MARKER.finditer(prompt))
        answer_match = OPTION_ANSWER.match(answer)
        if len(markers) >= 2 and answer_match:
            options = {
                mark[1]: prompt[mark.end():end].strip().rstrip("；;")
                for mark, end in zip(markers, [m.start() for m in markers[1:]] + [len(prompt)])
            }
            keys = tuple(re.findall(r"[A-D]", answer_match[1]))
            if set(keys) <= options.keys() and len(options) == len(markers):
                prompt = prompt[:markers[0].start()].rstrip()
                if prompt.endswith(("（", "(")):
                    prompt = prompt[:-1] + "（ ）"
                    last_key = markers[-1][1]
                    options[last_key] = re.sub(r"[)）][。.]?$", "", options[last_key])
                answer = keys
            else:
                options = {}

    if options:
        public = make_choice(question_id, "exercise", prompt, options, answer)
    else:
        public = QuizQuestion(
            id=question_id, source="exercise", type="free_response", prompt=prompt, options={},
        )
    return Question(public, row["id"], answer, explanation=properties.get("analysis"))


def read_bench(db, ids):
    rows = db.execute(
        """
        SELECT q.id, q.anchor_id, q.prompt, q.task, q.subtask,
               o.option_key, o.text, o.is_correct
        FROM bench_questions AS q JOIN bench_options AS o ON o.question_id = q.id
        WHERE q.id IN (SELECT value FROM json_each(?))
        ORDER BY q.id, o.position
        """,
        (json.dumps(ids),),
    )
    for question_id, group in groupby(rows, key=lambda row: row["id"]):
        items = list(group)
        row = items[0]
        options = {item["option_key"]: item["text"] for item in items}
        answers = tuple(item["option_key"] for item in items if item["is_correct"])
        public = make_choice(f"bench:{question_id}", "bench", row["prompt"], options, answers)
        yield Question(public, row["anchor_id"], answers, row["task"], row["subtask"])


@app.get("/api/quiz/{section_id}", response_model=SectionQuiz)
def quiz(section_id: str, db: Database):
    require_section(db, section_id)
    rows = db.execute(
        SECTION_QUESTIONS + """
        SELECT q.anchor_id AS id, q.source, q.bench_id, d.properties_json
        FROM section_questions AS q LEFT JOIN node_details AS d ON d.node_id = q.anchor_id
        WHERE q.section_id = ?
        ORDER BY LENGTH(q.anchor_id), q.anchor_id, q.bench_id
        """,
        (section_id,),
    ).fetchall()
    questions = [read_exercise(row).public for row in rows if row["source"] == "exercise"]
    bench_ids = [row["bench_id"] for row in rows if row["source"] == "bench"]
    questions.extend(question.public for question in read_bench(db, bench_ids))
    return SectionQuiz(section_id=section_id, questions=questions)


def find_question(db, question_id):
    source, _, source_id = question_id.partition(":")
    if source == "exercise":
        row = db.execute(
            """
            SELECT n.id, d.properties_json
            FROM nodes AS n JOIN node_details AS d ON d.node_id = n.id
            WHERE n.id = ? AND n.kind = 'Exercise'
            """,
            (source_id,),
        ).fetchone()
        if row is not None:
            return read_exercise(row)
    elif source == "bench" and source_id.isascii() and source_id.isdecimal() and len(source_id) <= 18:
        question = next(read_bench(db, [int(source_id)]), None)
        if question is not None:
            return question
    raise HTTPException(404, "未找到该题目。")


def normalize_response(text):
    return "".join(unicodedata.normalize("NFKC", text).split()).rstrip("。.!！")


def grade(question, submission):
    if question.public.type == "free_response":
        text = submission.response_text
        if not text or not text.strip() or submission.selected_options is not None:
            raise HTTPException(422, "文字题需要提交 response_text。")
        return normalize_response(text) == normalize_response(question.answer)

    selected = submission.selected_options
    if not selected or submission.response_text is not None:
        raise HTTPException(422, "选择题需要提交 selected_options。")
    keys = set(selected)
    if len(keys) != len(selected) or not keys <= question.public.options.keys():
        raise HTTPException(422, "作答包含无效或重复的选项。")
    if question.public.type == "single_choice" and len(keys) != 1:
        raise HTTPException(422, "单选题只能选择一项。")
    return keys == set(question.answer)


def assessed_concepts(db, anchor_id):
    return db.execute(
        """
        SELECT n.id, n.name, d.source_file, json_extract(d.properties_json, '$.definition') AS definition
        FROM nodes AS n LEFT JOIN node_details AS d ON d.node_id = n.id
        WHERE n.kind = 'Concept' AND (
            n.id = ? OR n.id IN (
                SELECT target_id FROM edges
                WHERE source_id = ? AND relation IN ('tests_concept', 'verifies')
            )
        )
        ORDER BY n.id
        """,
        (anchor_id, anchor_id),
    ).fetchall()


def evidence_for(db, question, concepts):
    relations = {
        "ground": ("tests_concept", "tests_skill"),
        "prereq": ("prerequisites_for",),
        "evidence": ("verifies",),
        "neighbor": ("relates_to",),
        "locate": ("appears_in", "leads_to"),
        None: ("tests_concept", "tests_skill"),
    }
    # Filter directed tasks by the direction the question asks about.
    if (question.task, question.subtask) in {("prereq", "subtask1"), ("evidence", "subtask1")}:
        anchor_side = "target_id"
    elif (question.task, question.subtask) in {("prereq", "subtask2"), ("evidence", "subtask2")}:
        anchor_side = "source_id"
    else:
        anchor_side = None

    params = (question.anchor_id, question.anchor_id, json.dumps(relations[question.task]))
    rows = db.execute(
        """
        SELECT e.source_id, e.target_id, e.relation, e.source_file, e.text,
               s.name AS source_name, t.name AS target_name
        FROM edge_evidence AS e
        JOIN nodes AS s ON s.id = e.source_id
        JOIN nodes AS t ON t.id = e.target_id
        WHERE (e.source_id = ? OR e.target_id = ?)
          AND e.relation IN (SELECT value FROM json_each(?))
        ORDER BY e.relation, e.source_id, e.target_id
        """,
        params,
    ).fetchall()
    if anchor_side:
        rows = [row for row in rows if row[anchor_side] == question.anchor_id]
    if isinstance(question.answer, tuple):
        correct_text = {question.public.options[key] for key in question.answer}
        matches = [
            row for row in rows if (
                row["target_name"] if row["source_id"] == question.anchor_id else row["source_name"]
            ) in correct_text
        ]
        if matches:
            rows = matches

    if not rows and concepts:
        # Exercise links carry no quotes in this release. Prefer source evidence
        # that defines, verifies or explains a prerequisite of an assessed concept.
        rows = db.execute(
            """
            WITH concepts(id) AS (SELECT value FROM json_each(?)),
            ranked AS (
                SELECT e.*,
                       ROW_NUMBER() OVER (
                           PARTITION BY c.id ORDER BY
                               CASE e.relation WHEN 'verifies' THEN 1 WHEN 'is_a' THEN 2 ELSE 3 END,
                               e.source_id, e.target_id, e.text
                       ) AS rank
                FROM concepts AS c JOIN edge_evidence AS e ON
                    (e.target_id = c.id AND e.relation IN ('verifies', 'prerequisites_for'))
                    OR (e.source_id = c.id AND e.relation = 'is_a')
            )
            SELECT DISTINCT source_id, target_id, relation, source_file, text
            FROM ranked WHERE rank = 1
            ORDER BY relation, source_id, target_id
            """,
            (json.dumps([row["id"] for row in concepts]),),
        ).fetchall()

    evidence = [
        {"kind": "edge_evidence", "text": row["text"], "source_file": row["source_file"],
         "source_id": row["source_id"], "target_id": row["target_id"], "relation": row["relation"]}
        for row in rows
    ]
    if not evidence:
        evidence = [
            {"kind": "concept_definition", "text": row["definition"],
             "source_file": row["source_file"], "node_id": row["id"]}
            for row in concepts if row["definition"]
        ]
    return evidence


def prerequisites(db, seed_ids):
    concepts = [
        dict(row)
        for row in db.execute(
            """
            WITH RECURSIVE seeds(id) AS (SELECT value FROM json_each(?)),
            upstream(id, hop) AS (
                SELECT id, 0 FROM seeds
                UNION
                SELECT e.source_id, u.hop + 1
                FROM upstream AS u JOIN edges AS e ON e.target_id = u.id
                WHERE u.hop < 2 AND e.relation = 'prerequisites_for'
            )
            SELECT n.id, n.name, n.book_id, MIN(u.hop) AS hop,
                   json_extract(d.properties_json, '$.definition') AS definition
            FROM upstream AS u JOIN nodes AS n ON n.id = u.id
            LEFT JOIN node_details AS d ON d.node_id = n.id
            WHERE n.kind = 'Concept' AND u.hop > 0 AND n.id NOT IN (SELECT id FROM seeds)
            GROUP BY n.id
            ORDER BY hop, n.id
            """,
            (json.dumps(seed_ids),),
        )
    ]
    locations = defaultdict(list)
    for row in db.execute(
        """
        SELECT * FROM concept_locations WHERE node_id IN (SELECT value FROM json_each(?))
        ORDER BY instr(node_id, book_id || '_') = 1 DESC, book_id,
                 LENGTH(chapter_id), chapter_id, LENGTH(section_id), section_id
        """,
        (json.dumps([concept["id"] for concept in concepts]),),
    ):
        location = dict(row)
        locations[location.pop("node_id")].append(location)
    for concept in concepts:
        concept["locations"] = locations[concept["id"]]
    return concepts


@app.post("/api/submit")
def submit(submission: Submission, db: Database):
    question = find_question(db, submission.question_id)
    correct = grade(question, submission)
    concepts = assessed_concepts(db, question.anchor_id)
    result = {
        "correct": correct,
        "correct_answer": question.answer,
        "evidence": evidence_for(db, question, concepts),
        "explanation": question.explanation,
    }
    if not correct:
        seeds = [row["id"] for row in concepts] or [question.anchor_id]
        result["prerequisite_diagnosis"] = prerequisites(db, seeds)
    return result
