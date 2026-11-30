from backend.app.data.catalog import CATALOG


def test_lists_the_whole_collection(client):
    recipes = client.get("/api/catalog").json()
    assert len(recipes) == len(CATALOG) >= 144
    tikka = next(r for r in recipes if r["name"] == "Chicken Tikka Masala")
    assert tikka["meal_types"] == ["dinner"]
    assert tikka["cost_per_serving"] > 0 and tikka["nutrition"]["calories"] > 0
    assert tikka["in_library"] is False


def test_add_to_library_once(client):
    added = client.post("/api/catalog/add", json={"name": "chana masala"})
    assert added.status_code == 201
    assert added.json()["name"] == "Chana Masala"
    assert client.post("/api/catalog/add", json={"name": "Chana Masala"}).status_code == 409
    listed = {r["name"]: r for r in client.get("/api/catalog").json()}
    assert listed["Chana Masala"]["in_library"] is True
    assert client.post("/api/catalog/add", json={"name": "Nope"}).status_code == 404


def test_flags_conflicts(client):
    client.post("/api/restrictions", json={"name": "Dairy", "kind": "allergy"})
    listed = {r["name"]: r for r in client.get("/api/catalog").json()}
    assert listed["Palak Paneer"]["conflicts"]
    assert not listed["Chana Masala"]["conflicts"]


def test_requires_sign_in(anon):
    assert anon.get("/api/catalog").status_code == 401
