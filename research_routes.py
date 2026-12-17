"""Flask routes for the four research modules.

Pages
-----
    /research                          hub
    /research/accident-types           Feature 1
    /research/hotspots-vs-controls     Feature 2
    /research/hotspot-trends           Feature 3
    /research/infrastructure           Feature 4

APIs
----
    /api/research/overview
    /api/research/accident-types
    /api/research/hotspots-vs-controls
    /api/research/hotspot-trends
    /api/research/infrastructure

Everything is read-only over the existing built datasets and research
snapshots; no existing route or template is replaced.
"""
from __future__ import annotations

import functools

from flask import jsonify, render_template, request

import research_analysis as RA


def _api_error(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return jsonify(fn(*args, **kwargs))
        except Exception as exc:  # keep the JSON contract even on bad input/files
            import logging
            import traceback
            logging.getLogger("n1-research").exception("Research API failed: %s", exc)
            traceback.print_exc()
            return jsonify({"error": f"Research module failed: {exc}"}), 500
    return wrapper


def init_research(app, data_dir=None) -> None:
    """Register the research pages and JSON APIs on ``app``."""
    data_dir_str = str(data_dir) if data_dir else None

    def bundle() -> dict:
        return RA.get_bundle(data_dir_str)

    # ------------------------------------------------------------------ pages
    @app.get("/research")
    def research_hub_page():
        return render_template("research_hub.html", active="research", research_page="hub")

    @app.get("/research/accident-types")
    def research_types_page():
        return render_template("research_types.html", active="research", research_page="types")

    @app.get("/research/hotspots-vs-controls")
    def research_compare_page():
        return render_template("research_compare.html", active="research",
                               research_page="controls")

    @app.get("/research/hotspot-trends")
    def research_trends_page():
        return render_template("research_trends.html", active="research", research_page="trends")

    @app.get("/research/infrastructure")
    def research_infra_page():
        return render_template("research_infra.html", active="research", research_page="infra")

    # -------------------------------------------------------------------- APIs
    @app.get("/api/research/overview")
    @_api_error
    def api_research_overview():
        return RA.payload_research_hub(bundle())

    @app.get("/api/research/accident-types")
    @_api_error
    def api_research_accident_types():
        args = request.args
        return RA.payload_accident_types(
            bundle(), year=args.get("year"), district=args.get("district"),
            category=args.get("category"), hotspot=args.get("hotspot"),
        )

    @app.get("/api/research/hotspots-vs-controls")
    @_api_error
    def api_research_hotspot_controls():
        args = request.args
        return RA.payload_hotspot_controls(
            bundle(), district=args.get("district"), section=args.get("section"),
            setting=args.get("setting"),
        )

    @app.get("/api/research/hotspot-trends")
    @_api_error
    def api_research_hotspot_trends():
        args = request.args
        return RA.payload_hotspot_trends(
            bundle(), year=args.get("year"), status=args.get("status"),
            district=args.get("district"), section=args.get("section"),
            only=args.get("only"),
        )

    @app.get("/api/research/infrastructure")
    @_api_error
    def api_research_infrastructure():
        args = request.args
        return RA.payload_infrastructure(
            bundle(), year=args.get("year"), district=args.get("district"),
            category=args.get("category"), hotspot=args.get("hotspot"),
            infra=args.get("infra"), threshold=args.get("threshold"),
        )
