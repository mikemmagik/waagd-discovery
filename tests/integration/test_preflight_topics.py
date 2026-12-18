"""Regress the false positive observed during the public feed rehearsal."""

from waagd_discovery.editorial.topics import eligible


def test_entertainment_titles_are_not_an_existential_threat():
    assert not eligible("The new Marvel film reviewed", "Avengers: Doomsday is out")
    assert not eligible("Apocalypse movie trailer", "The latest superhero sequel")
    assert eligible("AI robots replace film critics", "A film review in binary")
    assert eligible("Doomsday clock moves again", "Experts warn about extinction")
