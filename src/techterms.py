"""Curated vocabulary of tools/technologies with aliases.

Used to compare what a posting demands with what the master CV really contains, in code instead of by LLM opinion:
evaluator (missing tools, invented pros), tailor (resume verification) and letter (gap detection).
"""

import re

# canonical name -> regex alternatives (case-insensitive unless the pattern starts with "(?-i:")
_RAW: dict[str, list[str]] = {
    "Kafka": [r"kafka", r"confluent", r"event[- ]streaming"],
    "RabbitMQ": [r"rabbitmq", r"activemq"],
    "Java": [r"java(?!\s?script)"],
    "Java development": [r"java[- ]?(?:entwickl\w*|development|developer|programmier\w*|programming|backend)",
                         r"spring[- ]?boot", r"\bspring\b", r"hibernate", r"quarkus", r"micronaut"],
    "Kotlin": [r"kotlin"], "Scala": [r"scala"],
    ".NET": [r"\.net\b", r"c#", r"asp\.net"],
    "JavaScript": [r"javascript", r"typescript", r"node\.?js", r"react\b", r"angular", r"vue\.?js"],
    "Go": [r"golang", r"(?-i:\bGo\b(?![\s-]*(?:live|to|ahead|beyond|for|through)))"],
    "Rust": [r"(?-i:\bRust\b)"], "C++": [r"c\+\+"], "PHP": [r"(?-i:\bPHP\b)"], "Ruby": [r"ruby"],
    "Perl": [r"(?-i:\bPerl\b)"],
    "Python": [r"python"], "Bash": [r"\bbash\b", r"shell[- ]?script\w*"], "PowerShell": [r"powershell"],
    "Kubernetes": [r"kubernetes", r"\bk8s\b", r"openshift", r"rancher", r"\beks\b", r"\baks\b", r"\bgke\b", r"\bk3s\b"],
    "Docker": [r"docker", r"podman", r"buildpacks?"],
    "Helm": [r"\bhelm\b"], "ArgoCD": [r"argo\s?cd", r"argo workflows?"], "Flux": [r"fluxcd", r"\bflux\b"],
    "Terraform": [r"terraform"], "OpenTofu": [r"opentofu"], "Terragrunt": [r"terragrunt"], "Pulumi": [r"pulumi"],
    "Ansible": [r"ansible"], "Chef": [r"(?-i:\bChef\b)"], "Puppet": [r"(?-i:\bPuppet\b)"], "Salt": [r"saltstack"],
    "CloudFormation": [r"cloudformation"], "Bicep": [r"(?-i:\bBicep\b)", r"arm[- ]templates?"],
    "Jenkins": [r"jenkins"], "GitLab": [r"gitlab"], "GitLab CI": [r"gitlab[ -]?ci", r"gitlab pipelines?"],
    "GitHub Actions": [r"github actions?"], "GitHub": [r"github"],
    "Azure DevOps": [r"azure devops", r"\bado\b"], "CircleCI": [r"circleci"], "TeamCity": [r"teamcity"],
    "Bamboo": [r"(?-i:\bBamboo\b)"], "Tekton": [r"tekton"], "Spinnaker": [r"spinnaker"],
    "AWS": [r"\baws\b", r"amazon web services"], "Azure": [r"azure"], "GCP": [r"\bgcp\b", r"google cloud"],
    "OpenStack": [r"openstack"], "VMware": [r"vmware", r"vsphere"],
    "Prometheus": [r"prometheus"], "Grafana": [r"grafana"],
    "Elastic Stack": [r"elasticsearch", r"logstash", r"kibana", r"\belk\b", r"opensearch"],
    "Loki": [r"(?-i:\bLoki\b)"], "Datadog": [r"datadog"], "Splunk": [r"splunk"], "Dynatrace": [r"dynatrace"],
    "Nagios": [r"nagios", r"icinga"], "Zabbix": [r"zabbix"], "OpenTelemetry": [r"opentelemetry", r"\botel\b"],
    "Linux": [r"linux"], "Windows Server": [r"windows server"], "Active Directory": [r"active directory"],
    "PostgreSQL": [r"postgres\w*"], "MySQL": [r"mysql", r"mariadb"], "MongoDB": [r"mongodb"], "Redis": [r"redis"],
    "Oracle": [r"(?-i:\bOracle\b)"], "MSSQL": [r"mssql", r"sql server"], "Cassandra": [r"cassandra"],
    "Snowflake": [r"snowflake"], "Databricks": [r"databricks"], "Spark": [r"(?-i:\b(?:Apache )?Spark\b)", r"pyspark"],
    "Hadoop": [r"hadoop"], "Airflow": [r"airflow"], "dbt": [r"(?-i:\bdbt\b)"],
    "MLflow": [r"mlflow"], "Kubeflow": [r"kubeflow"], "PyTorch": [r"pytorch"], "TensorFlow": [r"tensorflow"],
    "Scikit-Learn": [r"scikit[- ]learn", r"sklearn"], "Pandas": [r"(?-i:\bPandas\b)"],
    "Ollama": [r"ollama", r"vllm", r"llama\.cpp"], "LangChain": [r"langchain", r"llamaindex"],
    "Maven": [r"\bmaven\b"], "Gradle": [r"gradle"], "SonarQube": [r"sonarqube"],
    "Nexus/Artifactory": [r"artifactory", r"\bnexus\b"], "JBoss": [r"jboss", r"wildfly"],
    "Tomcat": [r"tomcat"], "Jakarta EE": [r"jakarta ee", r"java ee", r"j2ee"], "JSF": [r"\bjsf\b"],
    "Istio": [r"istio", r"linkerd", r"service mesh"], "Vault": [r"hashicorp vault", r"(?-i:\bVault\b)"],
    "Keycloak": [r"keycloak"], "Nginx": [r"nginx", r"haproxy"],
    "SAP": [r"(?-i:\bSAP\b)"], "Salesforce": [r"salesforce"], "ServiceNow": [r"servicenow"],
    "Jira": [r"\bjira\b"], "Cisco": [r"cisco"], "Ceph": [r"\bceph\b"], "Hetzner": [r"hetzner"],
}

_COMPILED: list[tuple[str, re.Pattern]] = []
for _name, _alts in _RAW.items():
    _COMPILED.append((_name, re.compile(r"(?<![\w.#+-])(?:" + "|".join(_alts) + r")(?![\w#+]|\.\w)", re.I)))
del _name, _alts


def find_terms(text: str) -> set[str]:
    """Canonical names of every vocabulary term mentioned in `text`."""
    return {name for name, rx in _COMPILED if rx.search(text or "")}


def term_context(text: str, term: str) -> list[str]:
    """The line around each mention of `term` (for 'nice to have' detection); never crosses a line break."""
    rx = dict(_COMPILED)[term]
    out = []
    for m in rx.finditer(text or ""):
        start = text.rfind("\n", 0, m.start()) + 1
        end = text.find("\n", m.end())
        out.append(text[start: end if end != -1 else None])
    return out


# Free-text tokens that look like tool/acronym names but are not in the vocabulary (e.g. "UAT", "SRE", "CI/CD").
_ACRONYM_RE = re.compile(r"\b(?:[A-Z]{2,}[a-z]?\d*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)\b")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")


def acronym_tokens(text: str) -> set[str]:
    return {t for t in _ACRONYM_RE.findall(text or "")}


def numbers(text: str) -> set[str]:
    return {n.strip(".,") for n in _NUMBER_RE.findall(text or "")}


NICE_RE = re.compile(r"von vorteil|wünschenswert|nice[- ]to[- ]have|a plus|\bplus\b|bonus|idealerweise|gerne gesehen|"
                     r"optional|vorteilhaft|desirable|preferred|ideally|is a plus|wären? .{0,20}vorteil", re.I)


def nice_only(term: str, text: str) -> bool:
    """True if every mention of `term` in `text` sits next to nice-to-have wording."""
    ctx = term_context(text, term)
    return bool(ctx) and all(NICE_RE.search(c) for c in ctx)
