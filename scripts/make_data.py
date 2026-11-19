"""Generate the synthetic eval data (plan section 7): CVs, JDs, ground-truth labels.

Run: uv run python scripts/make_data.py

Everything is fictional. The ground truth is the structured dict each text is rendered from, so
the labels and the documents cannot drift apart. Fit bands in PAIR_BANDS are assigned by hand.
Writes to data/cvs, data/jds, data/labels (committed, so the eval is reproducible).
"""

import json
from datetime import datetime

from fpdf import FPDF

from src.paths import DATA_DIR

CVS = {
    "cv_01_fresh_grad": {
        "name": "Linh Tran",
        "email": "linh.tran@example.com",
        "location": "Da Nang, Vietnam",
        "summary": "Recent computer science graduate with a data analysis internship.",
        "years_experience": 0.5,
        "skills": ["Python", "SQL", "Pandas", "scikit-learn", "Git", "Flask"],
        "education": [
            {"degree": "BSc Computer Science", "school": "Lakeside University", "year": 2026}
        ],
        "experience": [
            {
                "title": "Data Analyst Intern",
                "company": "Brightwater Retail",
                "start": "2025-06",
                "end": "2025-12",
                "bullets": [
                    "Built weekly sales dashboards from SQL queries and Pandas notebooks.",
                    "Trained a scikit-learn churn model that reached 0.71 AUC on held-out data.",
                ],
            }
        ],
    },
    "cv_02_ml_engineer": {
        "name": "Marcus Oyelaran",
        "email": "marcus.oyelaran@example.com",
        "location": "Berlin, Germany",
        "summary": "ML engineer with 5 years shipping NLP and ranking models to production.",
        "years_experience": 5,
        "skills": [
            "Python",
            "PyTorch",
            "TensorFlow",
            "SQL",
            "Docker",
            "Kubernetes",
            "AWS",
            "MLflow",
            "Airflow",
            "FastAPI",
            "NLP",
        ],
        "education": [
            {"degree": "MSc Machine Learning", "school": "Rheinfeld Institute", "year": 2021}
        ],
        "experience": [
            {
                "title": "Senior ML Engineer",
                "company": "Kestrel Search",
                "start": "2023-02",
                "end": "present",
                "bullets": [
                    "Served a PyTorch ranking model behind FastAPI on Kubernetes (p95 40 ms).",
                    "Tracked experiments with MLflow and scheduled retraining in Airflow on AWS.",
                ],
            },
            {
                "title": "ML Engineer",
                "company": "Orchard Labs",
                "start": "2021-03",
                "end": "2023-01",
                "bullets": [
                    "Built a TensorFlow text classifier for support tickets; cut triage time by 30%.",
                    "Containerised training jobs with Docker.",
                ],
            },
        ],
    },
    "cv_03_backend_dev": {
        "name": "Priya Raman",
        "email": "priya.raman@example.com",
        "location": "Dublin, Ireland",
        "summary": "Backend developer with 7 years building JVM services for payments and logistics.",
        "years_experience": 7,
        "skills": [
            "Java",
            "Spring Boot",
            "PostgreSQL",
            "Kafka",
            "Docker",
            "Kubernetes",
            "AWS",
            "REST APIs",
            "Redis",
            "Python",
        ],
        "education": [
            {"degree": "BEng Software Engineering", "school": "Harbour College", "year": 2019}
        ],
        "experience": [
            {
                "title": "Senior Backend Engineer",
                "company": "Tidewell Logistics",
                "start": "2022-01",
                "end": "present",
                "bullets": [
                    "Designed Kafka-based event pipelines handling 2M messages a day.",
                    "Led migration of Spring Boot services to Kubernetes on AWS.",
                ],
            },
            {
                "title": "Backend Developer",
                "company": "Cobalt Pay",
                "start": "2019-07",
                "end": "2021-12",
                "bullets": [
                    "Maintained PostgreSQL-backed REST APIs and Redis caching for checkout.",
                    "Wrote Python tooling for reconciliation reports.",
                ],
            },
        ],
    },
}

# format: "pdf" (single column), "pdf2" (two columns) or "txt" (pasted text)
JDS = {
    "jd_01_northwind_ml_perception": {
        "format": "pdf",
        "company": "Northwind Robotics",
        "title": "ML Engineer, Perception",
        "location": "Hamburg, Germany",
        "work_mode": "hybrid",
        "salary": {"min": 85000, "max": 105000, "currency": "EUR"},
        "min_years": 3,
        "must_have": ["Python", "PyTorch", "Docker", "AWS", "MLflow"],
        "nice_to_have": ["Kubernetes", "ROS"],
        "apply_email": "careers@northwind-robotics.example",
        "about": "Northwind Robotics builds warehouse robots. The perception team trains vision models.",
    },
    "jd_02_northwind_junior_analyst": {
        "format": "txt",
        "company": "Northwind Robotics",
        "title": "Junior Data Analyst",
        "location": "Hamburg, Germany",
        "work_mode": "onsite",
        "salary": None,
        "min_years": None,
        "must_have": ["Python", "SQL", "Pandas"],
        "nice_to_have": ["scikit-learn", "Tableau"],
        "apply_email": "careers@northwind-robotics.example",
        "about": "Join the operations analytics team and turn fleet telemetry into decisions.",
    },
    "jd_03_northwind_staff_robotics": {
        "format": "txt",
        "company": "Northwind Robotics",
        "title": "Staff Robotics Software Engineer",
        "location": "Hamburg, Germany",
        "work_mode": "onsite",
        "salary": {"min": 130000, "max": 160000, "currency": "EUR"},
        "min_years": 8,
        "must_have": ["C++", "ROS", "Real-time systems", "Motion planning"],
        "nice_to_have": ["CUDA"],
        "apply_email": "careers@northwind-robotics.example",
        "about": "Own the real-time control stack that drives our robot fleet.",
    },
    "jd_04_lumen_backend": {
        "format": "txt",
        "company": "Lumen Health Analytics",
        "title": "Backend Engineer",
        "location": "Remote (EU)",
        "work_mode": "remote",
        "salary": {"min": 90000, "max": 110000, "currency": "USD"},
        "min_years": 4,
        "must_have": ["Java", "Spring Boot", "PostgreSQL", "Kafka", "Docker"],
        "nice_to_have": ["Kubernetes", "AWS"],
        "apply_email": "jobs@lumen-health.example",
        "about": "Lumen Health Analytics processes clinical trial data for research teams.",
    },
    "jd_05_lumen_nlp_scientist": {
        "format": "pdf2",
        "company": "Lumen Health Analytics",
        "title": "Data Scientist, NLP",
        "location": "Remote (EU)",
        "work_mode": "remote",
        "salary": None,
        "min_years": 3,
        "must_have": ["Python", "PyTorch", "NLP", "SQL"],
        "nice_to_have": ["Airflow"],
        "apply_email": "jobs@lumen-health.example",
        "about": "Extract structure from clinical notes with modern language models.",
    },
    "jd_06_lumen_vague_engineer": {
        "format": "txt",
        "company": "Lumen Health Analytics",
        "title": "Software Engineer",
        "location": "unknown",
        "work_mode": "unknown",
        "salary": None,
        "min_years": None,
        "must_have": [],
        "nice_to_have": [],
        "apply_email": "jobs@lumen-health.example",
        "about": "We are looking for a passionate engineer to join a fast-growing team and do great work.",
    },
    "jd_07_quillbrook_senior_backend": {
        "format": "pdf2",
        "company": "Quillbrook Payments",
        "title": "Senior Backend Engineer, Payments",
        "location": "Dublin, Ireland",
        "work_mode": "onsite",
        "salary": {"min": 120000, "max": 140000, "currency": "EUR"},
        "min_years": 6,
        "must_have": ["Java", "Kafka", "PostgreSQL", "Kubernetes", "AWS"],
        "nice_to_have": ["Redis"],
        "apply_email": "talent@quillbrook-pay.example",
        "about": "Quillbrook Payments moves money for small merchants across Europe.",
    },
    "jd_08_quillbrook_ml_platform": {
        "format": "txt",
        "company": "Quillbrook Payments",
        "title": "ML Platform Engineer",
        "location": "Dublin, Ireland",
        "work_mode": "hybrid",
        "salary": {"min": 110000, "max": 130000, "currency": "EUR"},
        "min_years": 4,
        "must_have": ["Python", "Kubernetes", "Airflow", "MLflow", "AWS", "Go"],
        "nice_to_have": ["Terraform"],
        "apply_email": "talent@quillbrook-pay.example",
        "about": "Build the platform that trains and serves our fraud models.",
    },
}

# Human-assigned fit band: 3 strong, 2 good with gaps, 1 stretch, 0 poor.
PAIR_BANDS = {
    "cv_01_fresh_grad": {
        "jd_01": 0,
        "jd_02": 3,
        "jd_03": 0,
        "jd_04": 0,
        "jd_05": 1,
        "jd_06": 1,
        "jd_07": 0,
        "jd_08": 0,
    },
    "cv_02_ml_engineer": {
        "jd_01": 3,
        "jd_02": 1,
        "jd_03": 0,
        "jd_04": 0,
        "jd_05": 3,
        "jd_06": 1,
        "jd_07": 0,
        "jd_08": 2,
    },
    "cv_03_backend_dev": {
        "jd_01": 0,
        "jd_02": 1,
        "jd_03": 0,
        "jd_04": 3,
        "jd_05": 1,
        "jd_06": 1,
        "jd_07": 3,
        "jd_08": 1,
    },
}


def render_cv(cv: dict) -> str:
    lines = [cv["name"], f"{cv['email']} | {cv['location']}", "", "SUMMARY", cv["summary"], ""]
    lines += ["SKILLS", ", ".join(cv["skills"]), "", "EXPERIENCE"]
    for job in cv["experience"]:
        lines.append(f"{job['title']}, {job['company']} ({job['start']} - {job['end']})")
        lines += [f"- {b}" for b in job["bullets"]]
        lines.append("")
    lines.append("EDUCATION")
    for e in cv["education"]:
        lines.append(f"{e['degree']}, {e['school']} ({e['year']})")
    return "\n".join(lines) + "\n"


def render_jd(jd: dict) -> str:
    lines = [f"{jd['title']} - {jd['company']}", f"Location: {jd['location']}", ""]
    lines += [jd["about"], ""]
    if jd["must_have"]:
        lines.append("What you need")
        if jd["min_years"]:
            lines.append(f"- {jd['min_years']}+ years of relevant experience")
        lines += [f"- {s}" for s in jd["must_have"]]
        lines.append("")
    if jd["nice_to_have"]:
        lines.append("Nice to have")
        lines += [f"- {s}" for s in jd["nice_to_have"]]
        lines.append("")
    if jd["salary"]:
        s = jd["salary"]
        lines += [f"Salary: {s['min']:,} - {s['max']:,} {s['currency']} per year", ""]
    if jd["work_mode"] != "unknown":
        lines += [f"Work mode: {jd['work_mode']}", ""]
    lines.append(f"To apply, email {jd['apply_email']}")
    return "\n".join(lines) + "\n"


def write_pdf(path, text: str, columns: int = 1) -> None:
    pdf = FPDF()
    pdf.set_creation_date(datetime(2026, 1, 1))  # fixed, so regenerating gives identical files
    pdf.set_margins(18, 18, 18)
    pdf.add_page()
    pdf.set_font("Helvetica", size=11)
    if columns == 1:
        pdf.multi_cell(0, 6, text)
    else:
        with pdf.text_columns(ncols=columns, gutter=8) as cols:
            cols.write(text)
    pdf.output(str(path))


def main() -> None:
    for sub in ("cvs", "jds", "labels"):
        (DATA_DIR / sub).mkdir(parents=True, exist_ok=True)

    for name, cv in CVS.items():
        text = render_cv(cv)
        (DATA_DIR / "cvs" / f"{name}.txt").write_text(text, encoding="utf-8")
        write_pdf(DATA_DIR / "cvs" / f"{name}.pdf", text)
        (DATA_DIR / "labels" / f"{name}.json").write_text(json.dumps(cv, indent=2) + "\n")

    for name, jd in JDS.items():
        text = render_jd(jd)
        kind = jd["format"]
        if kind == "txt":
            (DATA_DIR / "jds" / f"{name}.txt").write_text(text, encoding="utf-8")
        else:
            write_pdf(DATA_DIR / "jds" / f"{name}.pdf", text, 2 if kind == "pdf2" else 1)
        truth = {k: v for k, v in jd.items() if k not in ("format", "about")}
        (DATA_DIR / "labels" / f"{name}.json").write_text(json.dumps(truth, indent=2) + "\n")

    pairs = []
    for cv_name, bands in PAIR_BANDS.items():
        have = {s.lower() for s in CVS[cv_name]["skills"]}
        for prefix, band in bands.items():
            jd_name = next(n for n in JDS if n.startswith(prefix))
            must = JDS[jd_name]["must_have"]
            pairs.append(
                {
                    "cv": cv_name,
                    "jd": jd_name,
                    "fit_band": band,
                    "must_have_matched": [s for s in must if s.lower() in have],
                    "gaps": [s for s in must if s.lower() not in have],
                }
            )
    (DATA_DIR / "labels" / "pairs.json").write_text(json.dumps(pairs, indent=2) + "\n")
    print(f"{len(CVS)} CVs, {len(JDS)} JDs, {len(pairs)} labelled pairs written under {DATA_DIR}")


if __name__ == "__main__":
    main()
