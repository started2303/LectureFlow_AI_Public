import pytest
from app.services.numeric_evidence import mentions,numeric_guard


@pytest.mark.parametrize('source,translated',[
    ('Матрица одной строки или столбца называется вектором.','Бір қатар немесе бір бағаннан тұратын матрица вектор деп аталады.'),
    ('A matrix with one row or column is a vector.','Матрица одной строки или одного столбца называется вектором.'),
    ('Матрицы складываются только при одинаковых размерах.','Матрицалар бір-біріне тең өлшемдерде ғана қосылады.'),
])
def test_shared_quantity_and_reciprocal_pronoun_preserve_actual_numeric_meaning(source,translated):
    numeric_guard(translated,source)
    numeric_guard(source,translated)


@pytest.mark.parametrize('text',[
    'Бір-біріне тең өлшемдер.', 'Бір-бірімен салыстыру.', 'Бір-бірінен өзгеше.',
])
def test_reciprocal_pronouns_are_not_quantities(text):
    assert mentions(text)==()


def test_reciprocal_mask_does_not_hide_real_quantity_or_wrong_column_count():
    assert any(m.value=='2' for m in mentions('Екі матрицаны бір-бірімен салыстыру.'))
    with pytest.raises(ValueError):
        numeric_guard('Матрица двух столбцов.','Матрица одной строки или столбца.')
    with pytest.raises(ValueError):
        numeric_guard('The third column.','The first row or column.')


def test_indefinite_kazakh_determiner_does_not_hide_quantitative_one():
    assert mentions('Белгілі бір мөлшердегі ақпарат.')==()
    assert any(m.value=='1' for m in mentions('Белгілі бір мәтінде бір символ бар.'))
    with pytest.raises(ValueError):
        numeric_guard('Белгілі бір мәтінде 33 символ бар.','Мәтінде 13 символ бар.')
