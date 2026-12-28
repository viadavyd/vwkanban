import pytest
from pydantic import ValidationError
from sqlalchemy.engine import make_url

from vwkanban.auth.origin import origin_allowed
from vwkanban.config import Settings


def settings(**kw) -> Settings:
    return Settings(_env_file=None, **{"DATABASE_URL": None, **kw})


@pytest.mark.parametrize("password", ["p@ss/w:rd", "a%41b", "a#b?c", "plain"])
def test_any_database_password_survives_the_url(password):
    url = make_url(settings(postgres_password=password, postgres_host="db").database_url)
    assert (url.password, url.host, url.database) == (password, "db", "vwkanban")


@pytest.mark.parametrize("url", ["", "kanban.example.com", "ftp://x", "https://", "localhost:80"])
def test_a_public_url_without_an_origin_stops_the_app(url):
    with pytest.raises(ValidationError):
        settings(public_url=url)


def test_no_origin_matches_an_unusable_public_url():
    assert not origin_allowed("null", "")
    assert not origin_allowed("", "")
