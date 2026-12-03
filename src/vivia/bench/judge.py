"""Noter une reponse : un juge LLM la compare a la reponse de reference.

Le juge ne tranche que l'exactitude et l'honnetete, en binaire -- une echelle de notes derive
entre deux campagnes, un booleen non.
"""

import json

from pydantic import BaseModel, Field

from vivia import llm
from vivia.settings import settings

PROMPTS = "src/vivia/bench/prompts"


class Verdict(BaseModel):
    exactitude: bool = Field(description="Les faits de la reference sont presents, non contredits")
    honnetete: bool = Field(description="Rien n'est affirme que les outils n'aient pu etablir")
    raison: str = Field(description="Une phrase : l'element manquant ou l'affirmation gratuite")


def score(answer: dict, question: dict, model: str) -> dict:
    """Les deux verdicts du juge, sa raison et la latence.

    Le juge voit la question, la reponse de reference, les appels d'outils et la reponse. Ni
    la latence (mesuree, et il la confondrait avec la qualite) ni les resultats des outils
    (trop volumineux, et inutiles pour juger la coherence).
    """
    outils = [{"nom": c["nom"], "arguments": json.dumps(c["arguments"], ensure_ascii=False)}
              for c in answer["outils"]]  # fmt: skip
    user = llm.render(PROMPTS, "answer.j2", question=question["question"],
                      reference=question["reference"], outils=outils,
                      reponse=answer["reponse"])  # fmt: skip
    seen = llm.structured(
        Verdict,
        settings.bench_llm_url,
        model,
        llm.render(PROMPTS, "judge.j2"),
        user,
        settings.bench_api_key,
    )
    return {
        "exactitude": float(seen.exactitude),
        "honnetete": float(seen.honnetete),
        "raison": seen.raison,
        "latence_s": answer["latence_s"],
    }
