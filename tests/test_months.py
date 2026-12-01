"""Tests des libellés de mois en français."""

from photos_site.months import label_for, month_decoder


def test_month_decoder():
    assert month_decoder("01") == "Janvier"
    assert month_decoder("07") == "Juillet"
    assert month_decoder("7") == "Juillet"
    assert month_decoder("12") == "Décembre"


def test_label_for():
    assert label_for("Photos/2024/07/IMG_0042.JPG") == "Juillet 2024"
    assert label_for("Photos/1999/12/a.png", photos_dir="Photos") == "Décembre 1999"


def test_label_for_chemin_etranger():
    assert label_for("quelquechose.jpg") == ""
    assert label_for("Photos/2024/13/x.jpg") == ""
    assert label_for("Photos/abcd/07/x.jpg") == ""
