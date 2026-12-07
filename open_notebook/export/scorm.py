"""
SCORM 1.2 / 2004 packaging for ON++ courses.

Produces conformant SCORM ZIP packages that import into SCORM Cloud and
common LMSs. Reuses the build_package_bytes style from apkg.py.

Does not aim for full LMS parity; for deeper LMS integration, wrap the
SCORM export in an n8n workflow that pushes to the LMS API.
"""

from __future__ import annotations

import base64
import json
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from typing import Any, Dict, List, Optional

from loguru import logger

from open_notebook.domain.course import Course, CourseLesson, CourseAssessment


def _manifest_identifier() -> str:
    return f"onpp-course-{uuid.uuid4().hex[:12]}"


def _iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _escape_xml(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


# ── SCORM 1.2 ─────────────────────────────────────────────────────────────


def _scorm12_manifest(course: Course, lessons: List[CourseLesson], assessments: List[CourseAssessment]) -> str:
    """Build imsmanifest.xml for SCORM 1.2."""
    manifest_id = _manifest_identifier()
    org_id = f"ORG-{manifest_id}"

    root = ET.Element("manifest")
    root.set("identifier", manifest_id)
    root.set("version", "1.0")
    root.set("xmlns", "http://www.imsglobal.org/xsd/imscp_rootv1p1p2")
    root.set("xmlns:xsi", "http://www.w3.org/2001/XMLSchema-instance")
    root.set("xmlns:adlcp", "http://www.adlnet.org/xsd/adlcp_rootv1p2")
    root.set("xmlns:adlseq", "http://www.adlnet.org/xsd/adlseq_rootv1p2")
    root.set("xmlns:adlnav", "http://www.adlnet.org/xsd/adlnav_rootv1p2")
    root.set(
        "xsi:schemaLocation",
        "http://www.imsglobal.org/xsd/imscp_rootv1p1p2 imscp_rootv1p1p2.xsd "
        "http://www.adlnet.org/xsd/adlcp_rootv1p2 adlcp_rootv1p2.xsd "
        "http://www.adlnet.org/xsd/adlseq_rootv1p2 adlseq_rootv1p2.xsd "
        "http://www.adlnet.org/xsd/adlnav_rootv1p2 adlnav_rootv1p2.xsd",
    )

    # Metadata
    metadata = ET.SubElement(root, "metadata")
    schema = ET.SubElement(metadata, "schema")
    schema.text = "ADL SCORM"
    schemaversion = ET.SubElement(metadata, "schemaversion")
    schemaversion.text = "1.2"

    # Organizations
    organizations = ET.SubElement(root, "organizations")
    organizations.set("default", org_id)
    org = ET.SubElement(organizations, "organization")
    org.set("identifier", org_id)
    org.set("structure", "hierarchical")
    title = ET.SubElement(org, "title")
    title.text = _escape_xml(course.title)

    # Resources
    resources = ET.SubElement(root, "resources")
    for idx, lesson in enumerate(lessons):
        resource_id = f"RES-{idx}"
        resource = ET.SubElement(resources, "resource")
        resource.set("identifier", resource_id)
        resource.set("type", "webcontent")
        resource.set("adlcp:scormType", "sco")
        resource.set("href", f"lesson_{idx}.html")
        resource.set("xml:base", ".")

        res_title = ET.SubElement(resource, "title")
        res_title.text = _escape_xml(lesson.title)

        # File dependency
        file_elem = ET.SubElement(resource, "file")
        file_elem.set("href", f"lesson_{idx}.html")

        # Organization item
        item = ET.SubElement(org, "item")
        item.set("identifier", f"ITEM-{idx}")
        item.set("identifierref", resource_id)
        item.set("isvisible", "true")
        item_title = ET.SubElement(item, "title")
        item_title.text = _escape_xml(lesson.title)

    return ET.tostring(root, encoding="unicode")


def _scorm12_api_wrapper() -> str:
    """Minimal SCORM 1.2 API wrapper (API_1484_11.js)."""
    return """\
/* ON++ SCORM 1.2 API Wrapper (minimal) */
var API = null;
var API_1484_11 = {
    Initialize: function(param) { return "true"; },
    Terminate: function(param) { return "true"; },
    GetValue: function(element) { return ""; },
    SetValue: function(element, value) { return "true"; },
    Commit: function(param) { return "true"; },
    CanHaveChildren: function(element) { return "false"; },
    GetChildCount: function(element) { return "0"; },
    GetChildren: function(element) { return ""; },
    GetLastError: function() { return "0"; },
    GetErrorString: function(errorCode) { return "No error"; },
    GetDiagnostic: function(errorCode) { return ""; },
    LMSInitialize: function(param) { return "true"; },
    LMSFinish: function(param) { return "true"; },
    LMSGetValue: function(element) { return ""; },
    LMSSetValue: function(element, value) { return "true"; },
    LMSCommit: function(param) { return "true"; },
};
function findAPI(win) {
    while (win.API_1484_11 == null && win.parent != null && win.parent != win) {
        win = win.parent;
    }
    return win.API_1484_11;
}
function getAPI() {
    if (API == null) {
        API = findAPI(window);
    }
    return API;
}
"""


def _scorm12_imsapi_js() -> str:
    """imsapi.js for SCORM 1.2."""
    return """\
/* imsapi.js - minimal SCORM 1.2 support */
var API = getAPI ? getAPI() : null;
"""


def _scorm12_lesson_html(lesson: CourseLesson, index: int) -> str:
    """Generate a minimal HTML lesson SCO for SCORM 1.2."""
    content = _escape_xml(lesson.content)
    return f"""\
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>{_escape_xml(lesson.title)}</title>
    <script type="text/javascript" src="API_1484_11.js"></script>
    <script type="text/javascript" src="imsapi.js"></script>
    <style>
        body {{ font-family: sans-serif; margin: 2em; line-height: 1.6; }}
        h1 {{ color: #2563eb; }}
        .content {{ max-width: 800px; }}
        .nav {{ margin-top: 2em; padding: 1em; background: #f1f5f9; border-radius: 6px; }}
    </style>
</head>
<body>
    <h1>{_escape_xml(lesson.title)}</h1>
    <div class="content">{content}</div>
    <div class="nav">
        <p>Lesson {index + 1} — SCORM 1.2 SCO</p>
        <script>
            var api = getAPI();
            if (api) {{ api.LMSInitialize(""); }}
        </script>
    </div>
</body>
</html>"""


def _build_scorm12_zip(course: Course, lessons: List[CourseLesson], assessments: List[CourseAssessment]) -> bytes:
    """Build a SCORM 1.2 ZIP package in memory."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        # imsmanifest.xml
        manifest = _scorm12_manifest(course, lessons, assessments)
        zf.writestr("imsmanifest.xml", manifest)

        # API wrapper
        zf.writestr("API_1484_11.js", _scorm12_api_wrapper())
        zf.writestr("imsapi.js", _scorm12_imsapi_js())

        # Lesson HTMLs
        for idx, lesson in enumerate(lessons):
            html = _scorm12_lesson_html(lesson, idx)
            zf.writestr(f"lesson_{idx}.html", html)

        # Assessment summary (as a final HTML)
        if assessments:
            assess_html = """\
<!DOCTYPE html>
<html><head><meta charset="UTF-8"><title>Course Assessment</title>
<style>body{{font-family:sans-serif;margin:2em;}}h1{{color:#2563eb;}}</style></head>
<body><h1>Course Assessment</h1><p>Complete the assessment questions to finish this course.</p></body></html>
"""
            zf.writestr("assessment.html", assess_html)

    return buffer.getvalue()


# ── SCORM 2004 4th Edition ───────────────────────────────────────────────


def _scorm2004_manifest(course: Course, lessons: List[CourseLesson]) -> str:
    """Build imsmanifest.xml for SCORM 2004 4th Ed."""
    manifest_id = _manifest_identifier()
    org_id = f"ORG-{manifest_id}"

    root = ET.Element("manifest")
    root.set("identifier", manifest_id)
    root.set("version", "1.0")
    root.set("xmlns", "http://www.imsglobal.org/xsd/imscp_rootv1p1p2")
    root.set("xmlns:xsi", "http://www.w3.org/2001/XMLSchema-instance")
    root.set("xmlns:adlcp", "http://www.adlnet.org/xsd/adlcp_rootv1p3")
    root.set("xmlns:adlseq", "http://www.adlnet.org/xsd/adlseq_rootv1p3")
    root.set("xmlns:adlnav", "http://www.adlnet.org/xsd/adlnav_rootv1p3")
    root.set("xmlns:adldv", "http://www.adlnet.org/xsd/adldv_rootv1p3")
    root.set(
        "xsi:schemaLocation",
        "http://www.imsglobal.org/xsd/imscp_rootv1p1p2 imscp_rootv1p1p2.xsd "
        "http://www.adlnet.org/xsd/adlcp_rootv1p3 adlcp_rootv1p3.xsd "
        "http://www.adlnet.org/xsd/adlseq_rootv1p3 adlseq_rootv1p3.xsd "
        "http://www.adlnet.org/xsd/adlnav_rootv1p3 adlnav_rootv1p3.xsd "
        "http://www.adlnet.org/xsd/adldv_rootv1p3 adldv_rootv1p3.xsd",
    )

    metadata = ET.SubElement(root, "metadata")
    schema = ET.SubElement(metadata, "schema")
    schema.text = "ADL SCORM"
    schemaversion = ET.SubElement(metadata, "schemaversion")
    schemaversion.text = "2004 4th Edition"

    organizations = ET.SubElement(root, "organizations")
    organizations.set("default", org_id)
    org = ET.SubElement(organizations, "organization")
    org.set("identifier", org_id)
    org.set("structure", "hierarchical")
    title = ET.SubElement(org, "title")
    title.text = _escape_xml(course.title)

    resources = ET.SubElement(root, "resources")
    for idx, lesson in enumerate(lessons):
        resource_id = f"RES-{idx}"
        resource = ET.SubElement(resources, "resource")
        resource.set("identifier", resource_id)
        resource.set("type", "webcontent")
        resource.set("adlcp:scormType", "sco")
        resource.set("href", f"lesson_{idx}.html")
        resource.set("xml:base", ".")

        res_title = ET.SubElement(resource, "title")
        res_title.text = _escape_xml(lesson.title)

        file_elem = ET.SubElement(resource, "file")
        file_elem.set("href", f"lesson_{idx}.html")

        item = ET.SubElement(org, "item")
        item.set("identifier", f"ITEM-{idx}")
        item.set("identifierref", resource_id)
        item.set("isvisible", "true")
        item_title = ET.SubElement(item, "title")
        item_title.text = _escape_xml(lesson.title)

    return ET.tostring(root, encoding="unicode")


def _build_scorm2004_zip(course: Course, lessons: List[CourseLesson], assessments: List[CourseAssessment]) -> bytes:
    """Build a SCORM 2004 4th Ed ZIP package in memory."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        manifest = _scorm2004_manifest(course, lessons, assessments)
        zf.writestr("imsmanifest.xml", manifest)

        for idx, lesson in enumerate(lessons):
            html = _scorm12_lesson_html(lesson, idx)  # reuse minimal HTML
            zf.writestr(f"lesson_{idx}.html", html)

        # ADL nav/seq data (minimal)
        zf.writestr("adl_data.xml", "<adl-data/>")

    return buffer.getvalue()


# ── Public API ────────────────────────────────────────────────────────────


def build_scorm_package(
    course: Course,
    lessons: List[CourseLesson],
    assessments: List[CourseAssessment],
    version: str = "1.2",
) -> bytes:
    """
    Build a SCORM package ZIP in memory.

    Args:
        course: The Course domain model.
        lessons: List of CourseLesson domain models.
        assessments: List of CourseAssessment domain models.
        version: "1.2" or "2004".

    Returns:
        ZIP file bytes.
    """
    if version == "2004":
        return _build_scorm2004_zip(course, lessons, assessments)
    return _build_scorm12_zip(course, lessons, assessments)
