"""Module containing all API related code of the project."""


import marshmallow as ma
from flask import Flask
from flask.helpers import url_for
from flask.views import MethodView
from flask_smorest import Api
from flask_smorest import Blueprint as SmorestBlueprint

from .util import MaBaseSchema
from .v1_api import API_V1

"""A single API instance. All api versions should be blueprints."""
ROOT_API = Api(spec_kwargs={"title": "ms365_accountcreator API", "version": "v1.0"})


class ApiRootSchema(MaBaseSchema):
    title = ma.fields.String(required=True, allow_none=False, dump_only=True)
    v1 = ma.fields.Url(required=True, allow_none=False, dump_only=True)


ROOT_ENDPOINT = SmorestBlueprint(
    "api-root",
    "root",
    url_prefix="/api",
    description="The API endpoint pointing towards all api versions.",
)


@ROOT_ENDPOINT.route("/")
class RootView(MethodView):
    @ROOT_ENDPOINT.response(200, ApiRootSchema())
    def get(self) -> dict[str, str]:
        """Get the Root API information containing the links to all versions of this api."""
        return {
            "title": ROOT_API.spec.title,
            "v1": url_for("api-v1.RootView", _external=True),
        }


def register_root_api(app: Flask):
    """Register the API with the flask app."""
    ROOT_API.init_app(app)

    # register API blueprints (only do this after the API is registered with flask!)
    ROOT_API.register_blueprint(ROOT_ENDPOINT)
    ROOT_API.register_blueprint(API_V1)
