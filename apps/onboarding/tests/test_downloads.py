"""What a downloaded document is called."""
from apps.onboarding.services.names import download_name

PNG = {'mime_type': 'image/png', 'number': 1}


def test_a_download_is_named_after_the_person_and_the_document():
    assert download_name('Dhruv Agarwal', {**PNG, 'label': 'PAN card'}) == 'dhruvagarwal.pancard.png'
    assert download_name("Anne-Marie D'Souza", {'label': 'Aadhaar card', 'mime_type': 'application/pdf', 'number': 2}) == 'annemariedsouza.aadhaarcard.2.pdf'
    assert download_name('///', {**PNG, 'label': '..'}) == 'newjoiner.document.png'
    assert download_name('Priya Nair', {**PNG, 'label': 'फोटो'}) == 'priyanair.फोटो.png'
