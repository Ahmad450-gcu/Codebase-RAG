from app.rag.schemas import CodeReference, GroundedAnswer
from app.rag.verifier import AnswerVerifier


def verify(components, repo_id, answer_text, refs, context=""):
    store = components[0]
    return AnswerVerifier(store).verify(repo_id, GroundedAnswer(answer=answer_text, references=refs), context)


def test_correct_references_verify(components, indexed_repo):
    result = verify(components, indexed_repo, "`login` calls `create_token`.", [
        CodeReference(name="login", file_path="app/auth.py", start_line=3, end_line=7),
        CodeReference(name="create_token", file_path="app/tokens.py"),
    ])
    assert result.verified
    assert result.references[0].resolved_lines == (3, 7)


def test_invented_function_is_flagged(components, indexed_repo):
    result = verify(components, indexed_repo, "Tokens are refreshed by `refresh_token`.", [
        CodeReference(name="refresh_token", file_path="app/tokens.py"),
    ])
    assert not result.verified
    assert result.issues[0].kind == "symbol_not_found"


def test_real_function_cited_in_invented_file_points_to_real_location(components, indexed_repo):
    issue = verify(components, indexed_repo, "", [CodeReference(name="login", file_path="app/session.py")]).issues[0]
    assert issue.kind == "wrong_file"
    assert "app/auth.py" in issue.message


def test_invented_file_name_is_flagged(components, indexed_repo):
    result = verify(components, indexed_repo, "", [CodeReference(name="session.py", file_path="app/session.py")])
    assert result.issues[0].kind == "file_not_found"


def test_real_function_in_wrong_file_is_flagged_with_the_real_location(components, indexed_repo):
    result = verify(components, indexed_repo, "", [CodeReference(name="sign", file_path="app/auth.py")])
    issue = result.issues[0]
    assert issue.kind == "wrong_file"
    assert "app/tokens.py" in issue.message


def test_far_off_line_numbers_are_flagged(components, indexed_repo):
    result = verify(components, indexed_repo, "", [CodeReference(name="login", file_path="app/auth.py", start_line=90, end_line=99)])
    assert result.issues[0].kind == "wrong_lines"


def test_qualified_method_and_shortened_path_verify(components, indexed_repo):
    result = verify(components, indexed_repo, "", [CodeReference(name="UserStore.add_user", file_path="storage.py")])
    assert result.verified
    assert result.references[0].resolved_file == "app/storage.py"


def test_file_level_reference_verifies(components, indexed_repo):
    assert verify(components, indexed_repo, "", [CodeReference(name="tokens.py", file_path="app/tokens.py")]).verified


def test_unreferenced_unknown_identifier_in_answer_is_flagged(components, indexed_repo):
    result = verify(components, indexed_repo, "It calls `rotate_secret()` and `hmac.compare_digest`.", [])
    assert [i.subject for i in result.issues] == ["rotate_secret()"]


def test_plain_words_in_backticks_are_not_flagged(components, indexed_repo):
    assert verify(components, indexed_repo, "Pass a `token` and get a `username` back.", []).verified


def test_module_level_constant_reference_verifies(components, indexed_repo):
    result = verify(components, indexed_repo, "", [CodeReference(name="SECRET", file_path="app/tokens.py")])
    assert result.verified
    assert result.references[0].resolved_file == "app/tokens.py"


def test_name_that_is_only_used_not_assigned_is_still_flagged(components, indexed_repo):
    result = verify(components, indexed_repo, "", [CodeReference(name="PermissionError", file_path="app/auth.py")])
    assert result.issues[0].kind == "symbol_not_found"


def test_assignment_pattern_covers_common_languages():
    from app.rag.verifier import assignment_pattern

    assert assignment_pattern("LIMIT").search("LIMIT = 5")
    assert assignment_pattern("LIMIT").search("LIMIT: int = 5")
    assert assignment_pattern("LIMIT").search("export const LIMIT = 5;")
    assert assignment_pattern("LIMIT").search("static constexpr int LIMIT = 5;")
    assert assignment_pattern("LIMIT").search("#define LIMIT 5")
    assert not assignment_pattern("LIMIT").search("if LIMIT == 5:")
