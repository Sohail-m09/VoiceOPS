
from sqlalchemy.dialects import postgresql

from voiceops.rag.pipeline import _get_corpus_filter


def compile_filter(expression: object) -> str:
    return str(
        expression.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    ).lower()


def test_evaluation_filter_only_matches_marked_chunks():
    expression = _get_corpus_filter(evaluation_corpus=True)
    compiled = compile_filter(expression)

    assert "evaluation_corpus" in compiled
    assert "is true" in compiled


def test_normal_filter_excludes_evaluation_chunks():
    expression = _get_corpus_filter(evaluation_corpus=False)
    compiled = compile_filter(expression)

    assert "evaluation_corpus" in compiled
    assert "is false" in compiled
    assert "is null" in compiled
