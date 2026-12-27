import unittest

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
import app.models  # noqa: F401
from app.models.opportunity import Opportunity
from app.models.user import User
from app.services.validation_lab_service import (
    analyze_opportunity_validation,
    generate_validation_plan,
    record_validation_result,
)


class Phase5ValidationLabTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.db = self.Session()
        self.user = User(email="p5@example.com", password_hash="hashed", is_active=True)
        self.db.add(self.user)
        self.db.commit()
        self.db.refresh(self.user)

        self.opp = Opportunity(
            owner_user_id=self.user.id,
            canonical_key="local-bakery-orders:tiny",
            name="Local Bakery Order Form",
            description="Simple order intake tool for neighborhood bakeries",
            industry="Local & Traditional Businesses",
            problem_statement="Bakeries lose custom cake orders in WhatsApp threads",
            proposed_solution="Simple WhatsApp-to-order-sheet web form",
            opportunity_size="tiny_micro",
            business_model="Low-cost monthly subscription",
            status="discovered",
        )
        self.db.add(self.opp)
        self.db.commit()
        self.db.refresh(self.opp)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_validation_plan_never_auto_validates_opportunity(self):
        exps = generate_validation_plan(self.db, owner_user_id=self.user.id, opportunity=self.opp)
        self.assertEqual(len(exps), 3)
        for e in exps:
            self.assertTrue(e.is_hypothetical_plan)
            self.assertEqual(e.status, "planned")

        # Opportunity must NOT become 'validated' merely from generating a plan.
        opp_reloaded = self.db.scalar(select(Opportunity).where(Opportunity.id == self.opp.id))
        self.assertNotEqual(opp_reloaded.status, "validated")

        analysis = analyze_opportunity_validation(
            self.db, owner_user_id=self.user.id, opportunity_id=self.opp.id
        )
        self.assertEqual(analysis["planned_hypothetical_experiments"], 3)
        self.assertEqual(analysis["completed_real_experiments"], 0)
        self.assertEqual(analysis["verdict"], "gather_more_evidence")

    def test_real_recorded_results_update_validation_status_and_preserve_objections(self):
        exps = generate_validation_plan(self.db, owner_user_id=self.user.id, opportunity=self.opp)
        res = record_validation_result(
            self.db,
            owner_user_id=self.user.id,
            experiment=exps[0],
            outcome="confirmed",
            actual_notes="Interviewed 8 local bakery owners; 6 confirmed losing orders and 4 offered $15/mo.",
            problem_confirmed=True,
            willingness_to_pay_confirmed=True,
            participants_count=8,
            key_objections=["Needs mobile-friendly UI"],
            recommendation="continue",
        )
        self.assertEqual(res.outcome, "confirmed")
        self.assertFalse(exps[0].is_hypothetical_plan)
        self.assertEqual(exps[0].status, "completed")

        opp_reloaded = self.db.scalar(select(Opportunity).where(Opportunity.id == self.opp.id))
        self.assertEqual(opp_reloaded.status, "validated")

        analysis = analyze_opportunity_validation(
            self.db, owner_user_id=self.user.id, opportunity_id=self.opp.id
        )
        self.assertEqual(analysis["completed_real_experiments"], 1)
        self.assertTrue(analysis["problem_confirmed"])
        self.assertTrue(analysis["willingness_to_pay_confirmed"])
        self.assertEqual(analysis["verdict"], "continue")


if __name__ == "__main__":
    unittest.main()
