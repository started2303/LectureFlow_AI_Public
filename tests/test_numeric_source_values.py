"""Literal Kazakh numerical wording from the saved lecture and negative controls."""
import pytest

from app.services.numeric_evidence import formula_guard, mentions, numeric_guard


@pytest.mark.parametrize('phrase,value',[
    ('он бір',11),('он екі',12),('он үш',13),('он төрт',14),('он бес',15),
    ('он алты',16),('он жеті',17),('он сегіз',18),('он тоғыз',19),('он сегізге',18),
])
def test_kazakh_teens_are_single_source_quantities(phrase,value):
    assert {m.value for m in mentions(phrase)}=={str(value)}
    numeric_guard(f'{value} бит',phrase+' бит')
    numeric_guard(phrase+' бит',f'{value} бит')


@pytest.mark.parametrize('source',[
    'он және сегіз бит', 'сегіз бит', 'он бит', 'ten eight bits', 'десять восемь бит',
])
def test_separate_or_unrelated_numbers_cannot_support_eighteen(source):
    with pytest.raises(ValueError,match='unsupported numbers'):
        numeric_guard('18 bits',source)


def test_literal_one_and_a_half_supports_decimal_but_not_a_derived_conversion():
    source='Ақпарат көлемі бір жарым килобайт болса.'
    assert {m.value for m in mentions(source)}=={'1.5'}
    numeric_guard('Ақпарат көлемі 1,5 килобайт болса.',source)
    numeric_guard(source,'Ақпарат көлемі 1.5 килобайт болса.')
    with pytest.raises(ValueError,match='unsupported numbers'):
        numeric_guard('Ақпарат көлемі 153600 бит.',source)
    with pytest.raises(ValueError,match='unsupported numbers'):
        numeric_guard('Ақпарат көлемі 1,5 килобайт.','Ақпарат көлемі бір килобайт.')


def test_literal_formula_survives_and_variable_case_or_operation_changes_fail():
    source='N = 64; I = K * i; a_2 = 8.'
    formula_guard(source,source)
    for changed in ['n = 64','I = K / i','a_3 = 8']:
        with pytest.raises(ValueError):formula_guard(changed,source)
    with pytest.raises(ValueError):formula_guard('18 = 3 * 6','он сегіз бит')
def test_period_and_shell_labels_do_not_borrow_unrelated_ordinal_nouns():
    import pytest
    from app.services.numeric_evidence import numeric_guard

    source = ('The electrons for all elements in the third period occupy three electron shells. '
              'Their valence electrons occupy the fourth electron shell. In summary, the number of shells matters.')
    numeric_guard('Electron shells in third period. The valence electrons occupy the fourth electron shell.', source)
    with pytest.raises(ValueError, match='ordinal:period'):
        numeric_guard('The elements are in the fourth period.', source)
    with pytest.raises(ValueError, match='ordinal:shell'):
        numeric_guard('Their valence electrons occupy the third shell.', source)
