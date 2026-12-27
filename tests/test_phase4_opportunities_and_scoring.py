import unittest

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
import app.models  # noqa: F401
from app.models.opportunity import Opportunity
from app.models.opportunity_evaluation import OpportunityEvaluation
from app.models.opportunity_score import OpportunityScore
from app.models.user import User
from app.services.evidence_service import record_evidence
from app.services.opportunity_service import (
    compare_opportunities,
    discover_opportunities_from_intelligence,
    evaluate_opportunity,
    list_opportunities,
)
from app.services.pain_point_service import record_public_feedback_item


class Phase4OpportunitiesAndScoringTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.db = self.Session()
        self.user = User(email="p4@example.com", password_hash="hashed", is_active=True)
        self.db.add(self.user)
        self.db.commit()
        self.db.refresh(self.user)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_full_spectrum_discovery_deduplication_and_scale_fair_scoring(self):
        # 1. Tiny micro-tool pain point (local business)
        record_public_feedback_item(
            self.db,
            owner_user_id=self.user.id,
            topic="bakery order tracker",
            source_platform="hacker_news",
            source_url="https://news.ycombinator.com/item?id=9001",
            raw_text="Manual repetitive spreadsheet work every week for small bakery orders.",
            industry="Local & Traditional Businesses",
            opportunity_size_hint="tiny_micro",
        )
        # 2. Large enterprise pain point
        record_public_feedback_item(
            self.db,
            owner_user_id=self.user.id,
            topic="enterprise supply chain erp",
            source_platform="github_issues",
            source_url="https://github.com/org/erp/issues/1",
            raw_text="Enterprise ERP is too expensive and broken for global logistics.",
            industry="Logistics",
            opportunity_size_hint="large_enterprise",
        )
        self.db.commit()

        d1 = discover_opportunities_from_intelligence(self.db, owner_user_id=self.user.id)
        self.assertEqual(d1["opportunities_created"], 2)

        # Idempotent deduplication on second run
        d2 = discover_opportunities_from_intelligence(self.db, owner_user_id=self.user.id)
        self.assertEqual(d2["opportunities_created"], 0)

        opps = self.db.scalars(select(Opportunity).order_by(Opportunity.id.asc())).all()
        tiny_opp = next(o for o in opps if o.opportunity_size == "tiny_micro")
        ent_opp = next(o for o in opps if o.opportunity_size == "large_enterprise")

        ev_tiny = evaluate_opportunity(self.db, opportunity=tiny_opp)
        ev_ent = evaluate_opportunity(self.db, opportunity=ent_opp)

        # Scale-fairness: tiny_micro with low complexity & easy access should NOT lose to enterprise
        # purely on revenue size!
        self.assertIsNotNone(ev_tiny.total_score)
        self.assertIsNotNone(ev_ent.total_score)
        self.assertGreater(ev_tiny.total_score, ev_ent.total_score)

        # Unknown evidence must remain is_unknown=True with score=None (never forced to 0 or max).
        tiny_scores = self.db.scalars(
            select(OpportunityScore).where(OpportunityScore.evaluation_id == ev_tiny.id)
        ).all()
        unknown_criteria = [s for s in tiny_scores if s.is_unknown]
        self.assertGreater(len(unknown_criteria), 0)
        for uc in unknown_criteria:
            self.assertIsNone(uc.score)
            self.assertTrue(bool(uc.missing_information))

        # Historical scoring version & weights preservation when weights change.
        custom_weights = {
            "market_demand": 10,
            "problem_severity": 25,
            "willingness_to_pay": 15,
            "competition_gap": 15,
            "market_accessibility": 10,
            "development_feasibility": 10,
            "monetization_potential": 10,
            "differentiation": 5,
        }
        ev_v2 = evaluate_opportunity(
            self.db,
            opportunity=tiny_opp,
            weights_override=custom_weights,
            algorithm_version="v2.0-custom",
        )
        # Re-read original v1 evaluation — its snapshot must remain untouched!
        ev_v1_reloaded = self.db.scalar(
            select(OpportunityEvaluation).where(OpportunityEvaluation.id == ev_tiny.id)
        )
        self.assertEqual(ev_v1_reloaded.algorithm_version, "v1.0")
        self.assertEqual(ev_v1_reloaded.weights_snapshot_json["problem_severity"], 15)
        self.assertEqual(ev_v2.algorithm_version, "v2.0-custom")
        self.assertEqual(ev_v2.weights_snapshot_json["problem_severity"], 25)

        # Comparison & independent size/complexity filters
        cmp_res = compare_opportunities(
            self.db, owner_user_id=self.user.id, opportunity_ids=[tiny_opp.id, ent_opp.id]
        )
        self.assertEqual(cmp_res["count"], 2)

        only_tiny = list_opportunities(self.db, owner_user_id=self.user.id, size="tiny_micro")
        self.assertEqual(only_tiny["pagination"]["total"], 1)


if __name__ == "__main__":
    unittest.main()
