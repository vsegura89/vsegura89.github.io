#!/usr/bin/env python3
"""Genera el CV (HTML y PDF) para un perfil a partir de data/master.yaml.

Uso:
    python build.py backend-python            # dist/backend-python/{index.html,cv.pdf}
    python build.py backend-python --no-pdf   # solo el HTML
    python build.py backend-python --site     # además actualiza index.html en la raíz

El PDF se genera con Chrome/Chromium en modo headless. Si no cabe en una hoja,
el script falla en lugar de entregar un PDF con contenido cortado.
"""
import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROOT = Path(__file__).resolve().parent
CHROME_CANDIDATES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")

# Se añade solo a una copia temporal para comprobar si main recorta contenido.
OVERFLOW_PROBE = """
<script>
window.addEventListener('load', () => {
  const m = document.querySelector('main');
  document.documentElement.dataset.overflow = String(m.scrollHeight > m.clientHeight);
  document.documentElement.dataset.overflowPx = String(m.scrollHeight - m.clientHeight);
});
</script>
"""


def load_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_context(master: dict, profile: dict) -> dict:
    """Combina el contenido maestro con la selección del perfil."""
    jobs = {job["id"]: job for job in master["experience"]}
    experience = []
    for item in profile["experience"]:
        job = jobs.get(item["id"])
        if job is None:
            sys.exit(f"Error: el puesto '{item['id']}' del perfil no existe en master.yaml")
        bullets = {b["id"]: " ".join(b["text"].split()) for b in job["bullets"]}
        missing = [b for b in item["bullets"] if b not in bullets]
        if missing:
            sys.exit(f"Error: logros inexistentes en '{item['id']}': {', '.join(missing)}")
        experience.append({**job, "bullets": [bullets[b] for b in item["bullets"]]})

    unknown = [t for t in profile["technologies"] if t not in master["technologies"]]
    if unknown:
        sys.exit(f"Error: tecnologías que no están en el catálogo de master.yaml: {', '.join(unknown)}")

    return {
        "person": master["person"],
        "headline": profile["headline"],
        "summary": " ".join(profile["summary"].split()),
        "experience": experience,
        "technologies": profile["technologies"],
        "education": master["education"],
        "soft_skills": master["soft_skills"] if profile.get("include_soft_skills") else [],
    }


def render(context: dict, assets: str) -> str:
    env = Environment(
        loader=FileSystemLoader(ROOT / "template"),
        autoescape=True,
        undefined=StrictUndefined,  # una variable mal escrita falla en vez de quedar vacía
        trim_blocks=False,
        lstrip_blocks=False,
    )
    return env.get_template("cv.html.j2").render(**context, assets=assets)


def find_chrome() -> str:
    for name in CHROME_CANDIDATES:
        path = shutil.which(name)
        if path:
            return path
    sys.exit("Error: no encuentro Chrome/Chromium. Instálalo o usa --no-pdf.")


def run_chrome(chrome: str, args: list[str], no_sandbox: bool) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as profile_dir:
        cmd = [chrome, "--headless=new", "--disable-gpu", f"--user-data-dir={profile_dir}", *args]
        if no_sandbox:
            cmd.insert(1, "--no-sandbox")
        return subprocess.run(cmd, capture_output=True, text=True, timeout=90)


def check_fits_one_page(chrome: str, html_path: Path, no_sandbox: bool) -> None:
    """Falla si el contenido no cabe en la altura fija de la hoja."""
    probe = html_path.with_name("index.check.html")
    html = html_path.read_text(encoding="utf-8").replace("</body>", OVERFLOW_PROBE + "</body>")
    probe.write_text(html, encoding="utf-8")
    try:
        result = run_chrome(chrome, ["--virtual-time-budget=3000", "--dump-dom", probe.as_uri()], no_sandbox)
    finally:
        probe.unlink(missing_ok=True)
    overflow = re.search(r'data-overflow="(\w+)"', result.stdout)
    px = re.search(r'data-overflow-px="(-?\d+)"', result.stdout)
    if not overflow:
        sys.exit("Error: no pude comprobar si el contenido cabe en la página.\n" + result.stderr[-500:])
    if overflow.group(1) == "true":
        sys.exit(f"Error: el contenido NO cabe en una hoja (sobran {px.group(1)}px). "
                 "Quita logros o tecnologías del perfil.")


def make_pdf(chrome: str, html_path: Path, pdf_path: Path, no_sandbox: bool) -> int:
    run_chrome(chrome, ["--no-pdf-header-footer", f"--print-to-pdf={pdf_path}", html_path.as_uri()], no_sandbox)
    if not pdf_path.exists():
        sys.exit("Error: Chrome no generó el PDF.")
    return len(re.findall(rb"/Type\s*/Page[^s]", pdf_path.read_bytes()))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("profile", help="nombre del perfil (archivo de profiles/ sin .yaml)")
    parser.add_argument("--no-pdf", action="store_true", help="generar solo el HTML")
    parser.add_argument("--site", action="store_true", help="actualizar también index.html en la raíz")
    parser.add_argument("--no-chrome-sandbox", action="store_true",
                        help="pasar --no-sandbox a Chrome (necesario en algunos contenedores)")
    args = parser.parse_args()

    profile_path = ROOT / "profiles" / f"{args.profile}.yaml"
    if not profile_path.exists():
        available = ", ".join(sorted(p.stem for p in (ROOT / "profiles").glob("*.yaml")))
        sys.exit(f"Error: no existe el perfil '{args.profile}'. Disponibles: {available}")

    context = build_context(load_yaml(ROOT / "data" / "master.yaml"), load_yaml(profile_path))

    out_dir = ROOT / "dist" / args.profile
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / "index.html"
    html_path.write_text(render(context, assets="../../"), encoding="utf-8")
    print(f"HTML: {html_path.relative_to(ROOT)}")

    if args.site:
        (ROOT / "index.html").write_text(render(context, assets=""), encoding="utf-8")
        print("HTML: index.html (raíz)")

    if args.no_pdf:
        return

    chrome = find_chrome()
    check_fits_one_page(chrome, html_path, args.no_chrome_sandbox)
    pdf_path = out_dir / "cv.pdf"
    pages = make_pdf(chrome, html_path, pdf_path, args.no_chrome_sandbox)
    if pages != 1:
        sys.exit(f"Error: el PDF tiene {pages} páginas, debería tener 1.")
    print(f"PDF:  {pdf_path.relative_to(ROOT)} (1 página)")


if __name__ == "__main__":
    main()
