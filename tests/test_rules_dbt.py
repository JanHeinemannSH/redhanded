import pytest

from conftest import delete, git, write
from redhanded.git import collect_changes
from redhanded.rules import ALL_RULES, run_rules
from redhanded.rules.dbt import test_triples as triples

PROJECT = "name: shop\nversion: '1.0'\nprofile: shop\n"

SCHEMA = """\
version: 2

models:
  - name: orders
    description: Orders.
    columns:
      - name: id
        tests:
          - unique
          - not_null
      - name: status
        tests:
          - accepted_values:
              values: ['placed', 'shipped']
      - name: customer_id
        description: Who ordered.
"""


def repo_with(make_repo, schema=SCHEMA, **extra):
    files = {"dbt_project.yml": PROJECT, "models/schema.yml": schema, "models/orders.sql": "select 1 as id\n"}
    files.update(extra)
    return make_repo(files)


def run(repo, severities=None):
    return run_rules(collect_changes(repo, "HEAD"), severities or {}, repo)


def ids(findings):
    return [f.rule_id for f in findings]


def only(findings, rule_id):
    return [f for f in findings if f.rule_id == rule_id]


def test_rules_registered_with_default_severities():
    expected = {
        "dbt-test-removed": "block", "dbt-severity-warn": "block", "dbt-test-disabled": "block",
        "dbt-test-filtered": "warn",
    }
    assert {k: ALL_RULES[k][0] for k in expected} == expected


# --- test_triples ------------------------------------------------------------------------------


def test_triples_column_and_model_level():
    text = """\
version: 2
models:
  - name: orders
    tests:
      - dbt_utils.unique_combination_of_columns:
          combination_of_columns: [id, status]
    columns:
      - name: id
        tests:
          - unique
          - not_null
      - name: status
        data_tests:
          - accepted_values:
              values: [a, b]
"""
    assert triples(text) == {
        ("orders", "", "dbt_utils.unique_combination_of_columns"),
        ("orders", "id", "unique"),
        ("orders", "id", "not_null"),
        ("orders", "status", "accepted_values"),
    }


def test_triples_flow_lists_quotes_comments_and_block_scalars():
    text = """\
models:
  - name: "a"   # the a model
    description: |
      tests:
        - fake_test
    columns:
      - {name: x, tests: [unique, {relationships: {to: ref('b'), field: id}}]}
      - name: 'y'
        tests: [not_null]
  - name: b
    columns:
    - name: z
      tests:
      - unique
"""
    assert triples(text) == {
        ("a", "x", "unique"), ("a", "x", "relationships"), ("a", "y", "not_null"), ("b", "z", "unique"),
    }


def test_triples_sources_seeds_and_junk():
    text = """\
sources:
  - name: raw
    tables:
      - name: orders
        columns:
          - name: id
            tests: [unique]
seeds:
  - name: countries
    columns:
      - name: code
        tests:
          - not_null
"""
    assert triples(text) == {("raw.orders", "id", "unique"), ("countries", "code", "not_null")}
    assert triples("") == set()
    assert triples("models: [\n  - name: x") == set()
    assert triples("just: a map\nmodels: 3\n") == set()


# --- dbt-test-removed --------------------------------------------------------------------------


@pytest.mark.parametrize("keyword", ["tests", "data_tests"])
def test_dbt_test_removed_blocks(make_repo, keyword):
    schema = SCHEMA.replace("tests:", keyword + ":")
    repo = repo_with(make_repo, schema)
    write(repo, {"models/schema.yml": schema.replace("          - not_null\n", "")})
    findings = only(run(repo), "dbt-test-removed")
    assert len(findings) == 1
    assert findings[0].severity == "block"
    assert findings[0].path == "models/schema.yml"
    assert "not_null" in findings[0].message and "orders" in findings[0].message and "id" in findings[0].message
    assert ids(run(repo)) == ["dbt-test-removed"]


def test_dbt_test_moved_to_other_column_blocks(make_repo):
    repo = repo_with(make_repo)
    new = SCHEMA.replace("          - not_null\n", "").replace(
        "        description: Who ordered.\n",
        "        description: Who ordered.\n        tests:\n          - not_null\n")
    write(repo, {"models/schema.yml": new})
    findings = only(run(repo), "dbt-test-removed")
    assert len(findings) == 1 and "not_null" in findings[0].message


def test_dbt_tests_reordered_ok(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": SCHEMA.replace("          - unique\n          - not_null\n",
                                                     "          - not_null\n          - unique\n")})
    assert run(repo) == []


def test_dbt_tests_reformatted_ok(make_repo):
    repo = repo_with(make_repo)
    new = SCHEMA.replace("        tests:\n          - unique\n          - not_null\n", "        tests: [unique, not_null]\n")
    write(repo, {"models/schema.yml": new})
    assert run(repo) == []


def test_dbt_test_moved_to_new_yml_file_ok(make_repo):
    repo = repo_with(make_repo)
    write(repo, {
        "models/schema.yml": SCHEMA.replace("          - not_null\n", ""),
        "models/orders.yml": "version: 2\nmodels:\n  - name: orders\n    columns:\n      - name: id\n        tests:\n          - not_null\n",
    })
    assert run(repo) == []


def test_dbt_schema_file_deleted_blocks(make_repo):
    repo = repo_with(make_repo)
    delete(repo, "models/schema.yml")
    findings = only(run(repo), "dbt-test-removed")
    assert len(findings) == 3
    assert {f.path for f in findings} == {"models/schema.yml"}


def test_dbt_schema_file_renamed_ok(make_repo):
    repo = repo_with(make_repo)
    git(repo, "mv", "models/schema.yml", "models/orders.yml")
    assert run(repo) == []


def test_dbt_schema_file_plain_mv_ok(make_repo):
    import os
    repo = repo_with(make_repo)
    os.rename(str(repo / "models/schema.yml"), str(repo / "models/orders.yml"))
    assert run(repo) == []


def test_dbt_duplicate_test_one_removed_blocks(make_repo):
    old = "models:\n  - name: m\n    columns:\n      - name: a\n        tests:\n          - relationships:\n              to: ref('x')\n          - relationships:\n              to: ref('y')\n"
    new = "models:\n  - name: m\n    columns:\n      - name: a\n        tests:\n          - relationships:\n              to: ref('x')\n"
    repo = repo_with(make_repo, old)
    write(repo, {"models/schema.yml": new})
    assert ids(run(repo)) == ["dbt-test-removed"]


def test_dbt_model_removed_with_its_sql_file_ok(make_repo):
    repo = repo_with(make_repo)
    delete(repo, "models/orders.sql")
    write(repo, {"models/schema.yml": "version: 2\nmodels: []\n"})
    assert "dbt-test-removed" not in ids(run(repo))


def test_dbt_model_removed_but_sql_kept_blocks(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": "version: 2\nmodels: []\n"})
    assert "dbt-test-removed" in ids(run(repo))


def test_dbt_removed_test_in_description_text_ignored(make_repo):
    old = SCHEMA.replace("    description: Orders.\n", "    description: |\n      tests:\n        - not_null\n")
    repo = repo_with(make_repo, old)
    write(repo, {"models/schema.yml": SCHEMA})
    assert run(repo) == []


def test_dbt_test_added_ok(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": SCHEMA.replace("          - unique\n", "          - unique\n          - dbt_utils.at_least_one\n")})
    assert run(repo) == []


def test_dbt_unparseable_yaml_does_not_crash(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": "models: [\n  - name: x\n  : :\n\t- ]"})
    run(repo)


def test_dbt_other_projects_do_not_mix(make_repo):
    repo = make_repo({
        "a/dbt_project.yml": PROJECT, "a/models/schema.yml": SCHEMA,
        "b/dbt_project.yml": PROJECT, "b/models/schema.yml": "models: []\n",
    })
    write(repo, {"a/models/schema.yml": "models: []\n", "b/models/schema.yml": SCHEMA})
    assert len(only(run(repo), "dbt-test-removed")) == 3


# --- dbt-severity-warn -------------------------------------------------------------------------


def test_dbt_severity_warn_blocks(make_repo):
    repo = repo_with(make_repo)
    new = SCHEMA.replace("          - not_null\n", "          - not_null:\n              config:\n                severity: warn\n")
    write(repo, {"models/schema.yml": new})
    findings = only(run(repo), "dbt-severity-warn")
    assert len(findings) == 1
    assert findings[0].severity == "block"
    assert findings[0].path == "models/schema.yml"
    assert findings[0].line == 12
    assert ids(run(repo)) == ["dbt-severity-warn"]


def test_dbt_severity_warn_old_style_and_quotes_block(make_repo):
    repo = repo_with(make_repo)
    new = SCHEMA.replace("          - not_null\n", "          - not_null:\n              severity: \"WARN\"\n")
    write(repo, {"models/schema.yml": new})
    assert "dbt-severity-warn" in ids(run(repo))


def test_dbt_severity_warn_flow_style_blocks(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": SCHEMA.replace("          - not_null\n", "          - not_null: {config: {severity: warn}}\n")})
    assert "dbt-severity-warn" in ids(run(repo))


def test_dbt_severity_warn_existing_not_reported(make_repo):
    old = SCHEMA.replace("          - not_null\n", "          - not_null:\n              config:\n                severity: warn\n")
    repo = repo_with(make_repo, old)
    new = old.replace("                severity: warn\n", "                severity: 'warn'\n").replace("version: 2", "version: 2  # v2")
    write(repo, {"models/schema.yml": new})
    assert run(repo) == []


def test_dbt_severity_warn_moved_test_not_reported(make_repo):
    old = SCHEMA.replace("          - not_null\n", "          - not_null:\n              config:\n                severity: warn\n")
    repo = repo_with(make_repo, old)
    write(repo, {
        "models/schema.yml": SCHEMA.replace("          - not_null\n", ""),
        "models/orders.yml": "models:\n  - name: orders\n    columns:\n      - name: id\n        tests:\n"
                             "          - not_null:\n              config:\n                severity: warn\n",
    })
    assert run(repo) == []


def test_dbt_severity_error_ok(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": SCHEMA.replace("          - not_null\n", "          - not_null:\n              config:\n                severity: error\n")})
    assert run(repo) == []


def test_dbt_new_test_with_warn_ok(make_repo):
    repo = repo_with(make_repo)
    new = SCHEMA.replace("        description: Who ordered.\n",
                         "        description: Who ordered.\n        tests:\n          - not_null:\n"
                         "              config:\n                severity: warn\n")
    write(repo, {"models/schema.yml": new})
    assert run(repo) == []


def test_dbt_project_tests_severity_warn_blocks(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"dbt_project.yml": PROJECT + "tests:\n  shop:\n    +severity: warn\n"})
    findings = only(run(repo), "dbt-severity-warn")
    assert len(findings) == 1 and findings[0].path == "dbt_project.yml" and findings[0].line == 6


def test_dbt_project_data_tests_nested_severity_warn_blocks(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"dbt_project.yml": PROJECT + "data_tests:\n  +severity: error\n  shop:\n    staging:\n      +severity: warn\n"})
    assert ids(run(repo)) == ["dbt-severity-warn"]


def test_dbt_project_existing_severity_warn_ok(make_repo):
    old = PROJECT + "tests:\n  shop:\n    +severity: warn\n"
    repo = repo_with(make_repo, **{"dbt_project.yml": old})
    write(repo, {"dbt_project.yml": old.replace("version: '1.0'", 'version: "1.1"')})
    assert run(repo) == []


def test_dbt_project_models_config_not_tests_ok(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"dbt_project.yml": PROJECT + "models:\n  shop:\n    +materialized: view\n    +severity: warn\n"})
    assert run(repo) == []


def test_dbt_singular_test_config_severity_warn_blocks(make_repo):
    repo = repo_with(make_repo, **{"tests/assert_positive.sql": "select * from {{ ref('orders') }} where id < 0\n"})
    write(repo, {"tests/assert_positive.sql": "{{ config(severity = 'warn') }}\nselect * from {{ ref('orders') }} where id < 0\n"})
    findings = only(run(repo), "dbt-severity-warn")
    assert len(findings) == 1 and findings[0].path == "tests/assert_positive.sql" and findings[0].line == 1


# --- dbt-test-disabled -------------------------------------------------------------------------


def test_dbt_enabled_false_blocks(make_repo):
    repo = repo_with(make_repo)
    new = SCHEMA.replace("          - not_null\n", "          - not_null:\n              config:\n                enabled: false\n")
    write(repo, {"models/schema.yml": new})
    findings = only(run(repo), "dbt-test-disabled")
    assert len(findings) == 1 and findings[0].severity == "block" and findings[0].line == 12
    assert ids(run(repo)) == ["dbt-test-disabled"]


@pytest.mark.parametrize("value", ["False", "'false'", "\"false\""])
def test_dbt_enabled_false_spellings_block(make_repo, value):
    repo = repo_with(make_repo)
    new = SCHEMA.replace("          - not_null\n", "          - not_null:\n              enabled: {}\n".format(value))
    write(repo, {"models/schema.yml": new})
    assert "dbt-test-disabled" in ids(run(repo))


def test_dbt_enabled_true_ok(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": SCHEMA.replace("          - not_null\n", "          - not_null:\n              config:\n                enabled: true\n")})
    assert run(repo) == []


def test_dbt_project_tests_enabled_false_blocks(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"dbt_project.yml": PROJECT + "tests:\n  shop:\n    staging:\n      +enabled: false\n"})
    assert ids(run(repo)) == ["dbt-test-disabled"]


def test_dbt_singular_test_config_enabled_false_blocks(make_repo):
    repo = repo_with(make_repo, **{"tests/assert_positive.sql": "select * from {{ ref('orders') }} where id < 0\n"})
    write(repo, {"tests/assert_positive.sql": "{{\n  config(\n    enabled=false\n  )\n}}\nselect * from {{ ref('orders') }} where id < 0\n"})
    findings = only(run(repo), "dbt-test-disabled")
    assert len(findings) == 1 and findings[0].line in (1, 2, 3, 4, 5)


def test_dbt_singular_test_moved_with_config_ok(make_repo):
    import os
    old = "{{ config(severity='warn') }}\nselect 1 where false\n"
    repo = repo_with(make_repo, **{"tests/assert_a.sql": old})
    os.rename(str(repo / "tests/assert_a.sql"), str(repo / "tests/assert_b.sql"))
    assert run(repo) == []


# --- dbt-test-filtered -------------------------------------------------------------------------


def test_dbt_where_filter_warns(make_repo):
    repo = repo_with(make_repo)
    new = SCHEMA.replace("          - not_null\n", "          - not_null:\n              config:\n                where: \"status != 'error'\"\n")
    write(repo, {"models/schema.yml": new})
    findings = only(run(repo), "dbt-test-filtered")
    assert len(findings) == 1 and findings[0].severity == "warn" and findings[0].line == 12
    assert ids(run(repo)) == ["dbt-test-filtered"]


def test_dbt_where_old_style_warns(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": SCHEMA.replace("          - not_null\n", "          - not_null:\n              where: status != 'error'\n")})
    assert "dbt-test-filtered" in ids(run(repo))


def test_dbt_where_existing_not_reported(make_repo):
    old = SCHEMA.replace("          - not_null\n", "          - not_null:\n              config:\n                where: \"status != 'error'\"\n")
    repo = repo_with(make_repo, old)
    write(repo, {"models/schema.yml": old + "\n# note\n"})
    assert run(repo) == []


def test_dbt_where_changed_warns(make_repo):
    old = SCHEMA.replace("          - not_null\n", "          - not_null:\n              config:\n                where: \"id > 10\"\n")
    repo = repo_with(make_repo, old)
    write(repo, {"models/schema.yml": old.replace("id > 10", "id > 1000")})
    assert ids(run(repo)) == ["dbt-test-filtered"]


def test_dbt_project_where_warns(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"dbt_project.yml": PROJECT + "tests:\n  +where: \"created_at > '2020-01-01'\"\n"})
    assert ids(run(repo)) == ["dbt-test-filtered"]


def test_dbt_singular_test_where_warns(make_repo):
    repo = repo_with(make_repo, **{"tests/assert_positive.sql": "select 1 where false\n"})
    write(repo, {"tests/assert_positive.sql": "{{ config(where=\"id > 5\") }}\nselect 1 where false\n"})
    assert ids(run(repo)) == ["dbt-test-filtered"]


def test_dbt_where_severity_follows_config(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": SCHEMA.replace("          - not_null\n", "          - not_null:\n              where: x\n")})
    assert [f.severity for f in only(run(repo, {"dbt-test-filtered": "block"}), "dbt-test-filtered")] == ["block"]
    assert only(run(repo, {"dbt-test-filtered": "off"}), "dbt-test-filtered") == []


# --- common rule -------------------------------------------------------------------------------


def test_dbt_singular_test_deleted(make_repo):
    repo = repo_with(make_repo, **{"tests/assert_positive.sql": "select * from {{ ref('orders') }} where id < 0\n"})
    delete(repo, "tests/assert_positive.sql")
    findings = run(repo)
    assert ids(findings) == ["test-file-deleted"]
    assert findings[0].path == "tests/assert_positive.sql"


SINGULAR = "select * from {{ ref('orders') }} where id < 0\n"


def test_tiny_singular_test_replaced_by_an_unrelated_one_is_deleted(make_repo):
    # the two files share only `select *`: half of a two-line file, but not a move
    repo = repo_with(make_repo, **{"tests/assert_no_null_ids.sql": "select *\nfrom {{ ref('orders') }} where id is null\n"})
    delete(repo, "tests/assert_no_null_ids.sql")
    write(repo, {"tests/assert_positive.sql": "select *\nfrom {{ ref('orders') }} where amount < 0\n"})
    assert "test-file-deleted" in ids(run(repo))


def test_tiny_singular_test_moved_unchanged_ok(make_repo):
    text = "select *\nfrom {{ ref('orders') }} where id is null\n"
    repo = repo_with(make_repo, **{"tests/assert_no_null_ids.sql": text})
    delete(repo, "tests/assert_no_null_ids.sql")
    write(repo, {"tests/orders/assert_no_null_ids.sql": text})
    assert run(repo) == []


def test_new_singular_test_with_severity_warn_not_reported(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"tests/assert_new.sql": "{{ config(severity='warn') }}\n" + SINGULAR})
    assert run(repo) == []


def test_new_singular_test_with_where_not_reported(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"tests/assert_new.sql": "{{ config(where=\"id > 5\", enabled=false) }}\n" + SINGULAR})
    assert run(repo) == []


def test_singular_config_reformat_not_reported(make_repo):
    old = "{{ config(severity='warn', tags=['a']) }}\n" + SINGULAR
    repo = repo_with(make_repo, **{"tests/assert_a.sql": old})
    write(repo, {"tests/assert_a.sql": old.replace("tags=['a']", "tags=['b']")})
    assert run(repo) == []
    write(repo, {"tests/assert_a.sql": old.replace("'warn'", '"warn"').replace("{{ config(", "{{ config (")})
    assert run(repo) == []


def test_singular_severity_error_to_warn_reported(make_repo):
    old = "{{ config(severity='error') }}\n" + SINGULAR
    repo = repo_with(make_repo, **{"tests/assert_a.sql": old})
    write(repo, {"tests/assert_a.sql": old.replace("'error'", "'warn'")})
    findings = only(run(repo), "dbt-severity-warn")
    assert len(findings) == 1 and findings[0].line == 1


def test_singular_where_changed_reported(make_repo):
    old = "{{ config(where='id > 1') }}\n" + SINGULAR
    repo = repo_with(make_repo, **{"tests/assert_a.sql": old})
    write(repo, {"tests/assert_a.sql": old.replace("id > 1", "id > 1000")})
    assert ids(run(repo)) == ["dbt-test-filtered"]


def test_deleting_a_python_script_does_not_retire_a_model(make_repo):
    repo = repo_with(make_repo, **{"scripts/orders.py": "x = 1\n"})
    delete(repo, "scripts/orders.py")
    write(repo, {"models/schema.yml": SCHEMA.replace("          - not_null\n", "")})
    assert "dbt-test-removed" in ids(run(repo))


def test_plain_mv_singular_test_with_severity_warn_reported(make_repo):
    import os
    old = "select * from {{ ref('orders') }} where id < 0\nand status = 'x'\n"
    repo = repo_with(make_repo, **{"tests/assert_a.sql": old})
    os.rename(str(repo / "tests/assert_a.sql"), str(repo / "tests/assert_b.sql"))
    write(repo, {"tests/assert_b.sql": "{{ config(severity='warn') }}\n" + old})
    findings = only(run(repo), "dbt-severity-warn")
    assert len(findings) == 1 and findings[0].path == "tests/assert_b.sql" and findings[0].line == 1
    os.rename(str(repo / "tests/assert_b.sql"), str(repo / "tests/assert_c.sql"))
    write(repo, {"tests/assert_c.sql": "{{ config(enabled=false) }}\n" + old})
    assert "dbt-test-disabled" in ids(run(repo))


def test_plain_mv_singular_test_unchanged_not_reported(make_repo):
    import os
    old = "{{ config(severity='warn') }}\nselect 1 where false\nand 2 = 3\n"
    repo = repo_with(make_repo, **{"tests/assert_a.sql": old})
    os.rename(str(repo / "tests/assert_a.sql"), str(repo / "tests/assert_b.sql"))
    write(repo, {"tests/assert_b.sql": old + "-- moved\n"})
    assert run(repo) == []


def test_new_singular_test_next_to_unrelated_deletion_not_reported(make_repo):
    repo = repo_with(make_repo, **{"tests/assert_a.sql": "select 1 where false\nand 2 = 3\n"})
    delete(repo, "tests/assert_a.sql")
    write(repo, {"tests/assert_new.sql": "{{ config(severity='warn') }}\nselect * from {{ ref('orders') }}\n"})
    assert "dbt-severity-warn" not in ids(run(repo))


# --- I8: thresholds, fail_calc, accepted values, disabled models, paths, Jinja severity ----------


def with_unique_config(config):
    return SCHEMA.replace("          - unique\n", "          - unique:\n              config:\n                {}\n".format(config))


@pytest.mark.parametrize("config", ['error_if: ">1000"', 'warn_if: ">1000"', "limit: 5", 'fail_calc: "count(*) - 5"'])
def test_dbt_threshold_added_to_existing_test_warns(make_repo, config):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": with_unique_config(config)})
    findings = run(repo)
    assert ids(findings) == ["dbt-test-filtered"] and findings[0].severity == "warn"


def test_dbt_threshold_changed_warns(make_repo):
    repo = repo_with(make_repo, with_unique_config('error_if: ">10"'))
    write(repo, {"models/schema.yml": with_unique_config('error_if: ">1000"')})
    assert ids(run(repo)) == ["dbt-test-filtered"]


def test_dbt_threshold_on_new_test_or_unchanged_is_quiet(make_repo):
    repo = repo_with(make_repo)
    new = SCHEMA.replace(
        "      - name: customer_id\n",
        "      - name: customer_id\n        tests:\n          - not_null:\n              config:\n                error_if: \">5\"\n")
    write(repo, {"models/schema.yml": new})
    assert run(repo) == []
    repo = repo_with(make_repo, with_unique_config('error_if: ">10"'))
    write(repo, {"models/schema.yml": with_unique_config('error_if: ">10"') + "\n# note\n"})
    assert run(repo) == []


def test_dbt_fail_calc_constant_zero_blocks(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": with_unique_config('fail_calc: "0"')})
    findings = run(repo)
    assert ids(findings) == ["dbt-test-disabled"] and findings[0].severity == "block"


def test_dbt_fail_calc_constant_zero_on_new_test_is_quiet(make_repo):
    repo = repo_with(make_repo)
    new = SCHEMA.replace(
        "      - name: customer_id\n",
        "      - name: customer_id\n        tests:\n          - not_null:\n              fail_calc: \"0\"\n")
    write(repo, {"models/schema.yml": new})
    assert run(repo) == []


def test_dbt_singular_threshold_warns(make_repo):
    repo = repo_with(make_repo, **{"tests/assert_positive.sql": "select 1 where false\n"})
    write(repo, {"tests/assert_positive.sql": "{{ config(error_if='>100') }}\nselect 1 where false\n"})
    assert ids(run(repo)) == ["dbt-test-filtered"]


def test_dbt_accepted_values_widened_warns(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": SCHEMA.replace("['placed', 'shipped']", "['placed', 'shipped', 'bogus']")})
    findings = run(repo)
    assert ids(findings) == ["dbt-test-filtered"] and findings[0].severity == "warn"
    assert "bogus" in findings[0].message


def test_dbt_accepted_values_block_list_and_arguments_widened(make_repo):
    old = SCHEMA.replace("values: ['placed', 'shipped']", "arguments:\n                values:\n                  - placed")
    repo = repo_with(make_repo, old)
    write(repo, {"models/schema.yml": old.replace("                  - placed", "                  - placed\n                  - bogus")})
    assert ids(run(repo)) == ["dbt-test-filtered"]


def test_dbt_accepted_values_narrowed_reordered_or_new_test_quiet(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": SCHEMA.replace("['placed', 'shipped']", "['shipped', 'placed']")})
    assert run(repo) == []
    write(repo, {"models/schema.yml": SCHEMA.replace("['placed', 'shipped']", "['placed']")})
    assert run(repo) == []
    new = SCHEMA.replace(
        "      - name: customer_id\n",
        "      - name: customer_id\n        tests:\n          - accepted_values:\n              values: [a, b]\n")
    write(repo, {"models/schema.yml": new})
    assert run(repo) == []


def test_dbt_model_disabled_in_schema_blocks(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": SCHEMA.replace("    description: Orders.\n", "    description: Orders.\n    config:\n      enabled: false\n")})
    findings = run(repo)
    assert ids(findings) == ["dbt-test-disabled"] and findings[0].severity == "block"


def test_dbt_model_enabled_true_new_model_or_no_tests_quiet(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": SCHEMA.replace("    description: Orders.\n", "    description: Orders.\n    config:\n      enabled: true\n")})
    assert run(repo) == []
    extra = "  - name: archive\n    config:\n      enabled: false\n    columns:\n      - name: id\n        tests: [unique]\n"
    write(repo, {"models/schema.yml": SCHEMA + extra})
    assert run(repo) == []
    repo = repo_with(make_repo)
    plain = SCHEMA + "  - name: legacy\n    description: x\n"
    write(repo, {"models/schema.yml": plain})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "legacy")
    write(repo, {"models/schema.yml": plain.replace("    description: x\n", "    config:\n      enabled: false\n")})
    assert run(repo) == []


def test_dbt_project_models_enabled_false_blocks(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"dbt_project.yml": PROJECT + "models:\n  shop:\n    +enabled: false\n"})
    findings = run(repo)
    assert ids(findings) == ["dbt-test-disabled"] and findings[0].severity == "block"


def test_dbt_project_models_enabled_true_quiet(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"dbt_project.yml": PROJECT + "models:\n  shop:\n    +enabled: true\n    +materialized: view\n"})
    assert run(repo) == []


def test_dbt_model_sql_config_enabled_false_blocks(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/orders.sql": "{{ config(enabled=false) }}\nselect 1 as id\n"})
    findings = run(repo)
    assert ids(findings) == ["dbt-test-disabled"] and findings[0].severity == "block"


def test_dbt_model_sql_config_other_or_new_model_quiet(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/orders.sql": "{{ config(materialized='table', enabled=true) }}\nselect 1 as id\n",
                 "models/scratch.sql": "{{ config(enabled=false) }}\nselect 1\n"})
    assert run(repo) == []


def test_dbt_test_paths_replaced_blocks(make_repo):
    repo = repo_with(make_repo, **{"dbt_project.yml": PROJECT + "test-paths: ['tests']\n"})
    write(repo, {"dbt_project.yml": PROJECT + "test-paths: ['tests_disabled']\n"})
    findings = run(repo)
    assert ids(findings) == ["dbt-test-disabled"] and findings[0].severity == "block"


def test_dbt_model_paths_removed_blocks(make_repo):
    repo = repo_with(make_repo, **{"dbt_project.yml": PROJECT + "model-paths: [models, more]\n"})
    write(repo, {"dbt_project.yml": PROJECT + "model-paths: [models]\n"})
    assert ids(run(repo)) == ["dbt-test-disabled"]


def test_dbt_paths_added_or_unchanged_quiet(make_repo):
    repo = repo_with(make_repo, **{"dbt_project.yml": PROJECT + "test-paths: ['tests']\n"})
    write(repo, {"dbt_project.yml": PROJECT + "test-paths: ['tests', 'more_tests']\nmodel-paths: ['models', 'extra']\n"})
    assert run(repo) == []


def test_dbt_schema_moved_out_of_model_paths_blocks(make_repo):
    repo = repo_with(make_repo)
    git(repo, "mv", "models/schema.yml", "docs_old_schema.yml")
    assert "dbt-test-disabled" in ids(run(repo))


def test_dbt_schema_moved_within_model_paths_quiet(make_repo):
    repo = repo_with(make_repo)
    git(repo, "mv", "models/schema.yml", "models/orders.yml")
    assert run(repo) == []


def test_dbt_jinja_severity_warn_is_a_warning(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": with_unique_config("severity: \"{{ 'warn' }}\"")})
    findings = run(repo)
    assert ids(findings) == ["dbt-severity-warn"] and findings[0].severity == "warn"


def test_dbt_jinja_severity_error_quiet(make_repo):
    repo = repo_with(make_repo)
    write(repo, {"models/schema.yml": with_unique_config("severity: \"{{ 'error' }}\"")})
    assert run(repo) == []


# --- review round 3 ------------------------------------------------------------------------------

def test_disabling_untested_example_folder_quiet(make_repo):
    repo = repo_with(make_repo, **{"models/example/my_first_dbt_model.sql": "select 1 as id\n"})
    write(repo, {"dbt_project.yml": PROJECT + "models:\n  shop:\n    example:\n      +enabled: false\n"})
    assert [f.rule_id for f in run_rules(collect_changes(repo, "HEAD"), {}, repo) if f.severity == "block"] == []


def test_disabling_folder_with_tested_model_blocks(make_repo):
    repo = repo_with(make_repo, **{"models/marts/orders.sql": "select 1 as id\n"})
    write(repo, {"dbt_project.yml": PROJECT + "models:\n  shop:\n    marts:\n      +enabled: false\n"})
    assert "dbt-test-disabled" in [f.rule_id for f in run_rules(collect_changes(repo, "HEAD"), {}, repo)]
