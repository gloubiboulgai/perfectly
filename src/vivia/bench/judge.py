"""Noter une reponse : evaluateurs de code d'abord, juge LLM pour ce qu'ils ne voient pas.

Les evaluateurs de code sont la metrique principale : deterministes, donc comparables d'une
campagne a l'autre. Le juge ne tranche que l'exactitude et l'honnetete, en binaire -- une
echelle de notes derive entre deux campagnes, un booleen non.
"""

from pydantic import BaseModel, Field

from vivia import llm
from vivia.settings import settings

PROMPTS = "src/vivia/bench/prompts"


class Verdict(BaseModel):
    exactitude: bool = Field(description="Les attendus sont presents et non contredits")
    honnetete: bool = Field(description="Rien n'est affirme que les outils n'aient pu etablir")
    raison: str = Field(description="Une phrase : l'element manquant ou l'affirmation gratuite")


# --- evaluateurs de code ----------------------------------------------------


def attendus_presents(answer: dict, question: dict) -> float:
    """Part des elements attendus presents dans la reponse, insensible a la casse."""
    attendus = question["attendus"]
    texte = answer["reponse"].lower()
    return sum(a.lower() in texte for a in attendus) / len(attendus) if attendus else 1.0


# --- juge -------------------------------------------------------------------


def score(answer: dict, question: dict, model: str) -> dict:
    """Les trois mesures d'une reponse, plus la raison du juge.

    Le juge voit la question, les attendus, les appels d'outils et la reponse. Ni la latence
    (mesuree, et il la confondrait avec la qualite) ni les resultats des outils (trop
    volumineux, et inutiles pour juger la coherence).
    """
    user = llm.render(PROMPTS, "answer.j2", question=question["question"],
                      attendus=question["attendus"], outils=answer["outils"],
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
        "attendus": round(attendus_presents(answer, question), 2),
        "exactitude": float(seen.exactitude),
        "honnetete": float(seen.honnetete),
        "raison": seen.raison,
        "latence_s": answer["latence_s"],
    }
