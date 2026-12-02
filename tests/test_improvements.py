from app.services import improvements as imp


def test_draf_dari_judul_dan_description():
    row = {"ref": "C-1", "title": "FX-Ubah nama file", "org_name": "eComm",
           "description": "<p>Ganti nama file soh &amp; kirim harian</p>", "close_date": "2026-10-02"}
    assert imp.build_items([row])[0].text == "Ubah nama file, Ganti nama file soh & kirim harian. Requested by eComm"


def test_description_double_encoded_dan_label_template():
    assert imp.purpose_of("&lt;p&gt;Description Current Condition A &amp;amp; B&lt;/p&gt;") == "A & B"
