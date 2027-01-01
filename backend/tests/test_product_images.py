import pytest
"""Product photos: HQ uploads, clients see them, files live in the database (survive deploys)."""
import io

from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile


def photo(w=3000, h=2000, fmt="PNG"):
    b = io.BytesIO()
    Image.new("RGBA" if fmt == "PNG" else "RGB", (w, h), (200, 120, 90, 255) if fmt == "PNG" else (200, 120, 90)).save(b, fmt)
    return SimpleUploadedFile(f"p.{fmt.lower()}", b.getvalue(), content_type=f"image/{fmt.lower()}")


def test_upload_shown_to_clients_and_kept_in_database(api, owner, tess, jb, client):
    from catalog.models import Product
    from core.models import StoredFile
    p = Product.objects.filter(is_backbar=False, outlets=jb).first()
    Product.objects.filter(pk=p.pk).update(sold_in_eshop=True, is_active=True, normal_price=59)
    r = api(owner).post(f"/api/products/{p.pk}/images", {"image": photo()}, format="multipart")
    assert r.status_code == 201, r.data
    url = r.data["images"][0]["url"]
    assert "/api/files/products/" in url
    f = StoredFile.objects.get()
    assert f.content_type == "image/jpeg" and f.size < 600_000
    im = Image.open(io.BytesIO(bytes(f.data)))
    assert max(im.size) == 1600
    # anyone can load a product photo; clients get it in the product list
    got = client.get(url[url.index("/api/"):])
    assert got.status_code == 200 and got["Content-Type"] == "image/jpeg" and "immutable" in got["Cache-Control"]
    rows = api(tess).get("/api/products").data
    rows = rows["results"] if isinstance(rows, dict) else rows
    assert next(x for x in rows if x["id"] == p.pk)["images"][0]["url"] == url
    # second photo made main, then removed
    r2 = api(owner).post(f"/api/products/{p.pk}/images", {"image": photo(800, 800, "JPEG")}, format="multipart")
    second = r2.data["images"][1]["id"]
    assert api(owner).post(f"/api/products/{p.pk}/images/first", {"image": second}, format="json").data["images"][0]["id"] == second
    left = api(owner).delete(f"/api/products/{p.pk}/images/{second}").data["images"]
    assert len(left) == 1 and StoredFile.objects.count() == 1


def test_rules(api, owner, cindy, jb):
    from catalog.models import Product
    p = Product.objects.filter(outlets=jb).first()
    assert api(cindy).post(f"/api/products/{p.pk}/images", {"image": photo(10, 10)}, format="multipart").status_code == 403
    bad = SimpleUploadedFile("x.jpg", b"not an image", content_type="image/jpeg")
    assert api(owner).post(f"/api/products/{p.pk}/images", {"image": bad}, format="multipart").status_code == 400


def test_private_files_need_a_signed_link(client, db):
    from django.core.files.base import ContentFile
    from django.core.files.storage import default_storage
    name = default_storage.save("leave/2026/12/mc.pdf", ContentFile(b"%PDF-1.4 secret"))
    url = default_storage.url(name)
    assert "?s=" in url
    assert client.get(f"/api/files/{name}").status_code == 404
    assert client.get(url[url.index("/api/"):]).content == b"%PDF-1.4 secret"


@pytest.fixture(autouse=True)
def _app_prices_on(db, settings):
    """These tests cover the in-app shop with prices switched on (APP_PRODUCT_PRICES)."""
    settings.SEDUISANT = {**settings.SEDUISANT, "APP_PRODUCT_PRICES": True}
    from django.core.cache import cache
    cache.clear()
