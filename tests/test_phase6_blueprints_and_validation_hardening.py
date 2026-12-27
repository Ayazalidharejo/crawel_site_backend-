import unittest

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
import app.models  # noqa: F401
from app.models.blueprint_milestone import BlueprintMilestone
from app.models.blueprint_version import BlueprintVersion
from app.models.opportunity import Opportunity
from app.models.user import User
from app.services.blueprint_service import (
    export_blueprint_markdown,
    generate_business_blueprint,
    update_blueprint_section,
)
from app.services.validation_lab_service import (
    generate_validation_plan,
    record_validation_result,
)


class Phase6BlueprintsAndValidationHardeningTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.db = self.Session()
        self.user = User(email="p6@example.com", password_hash="hashed", is_active=True)
        self.db.add(self.user)
        self.db.commit()
        self.db.refresh(self.user)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_validation_hardening_method_aware_threshold_and_contradiction_gate(self):
        opp = Opportunity(
            owner_user_id=self.user.id,
            canonical_key="hardening-test",
            name="Neighborhood Repair Booking",
            description="Local service booking",
            industry="Local & Traditional Businesses",
            problem_statement="Missed repair appointments",
            proposed_solution="Simple SMS reminder service",
            opportunity_size="tiny_micro",
            business_model="Small monthly fee",
        )
        self.db.add(opp)
        self.db.commit()
        self.db.refresh(opp)

        exps = generate_validation_plan(self.db, owner_user_id=self.user.id, opportunity=opp)
        # Only 2 interviews (< min 5) must NOT mark opportunity validated!
        record_validation_result(
            self.db,
            owner_user_id=self.user.id,
            experiment=exps[0],
            outcome="confirmed",
            actual_notes="Only spoke to 2 shops so far.",
            problem_confirmed=True,
            willingness_to_pay_confirmed=True,
            participants_count=2,
        )
        self.db.refresh(opp)
        self.assertEqual(opp.status, "needs_more_evidence")

        # 6 interviews WITH contradicting evidence must still NOT auto-validate!
        record_validation_result(
            self.db,
            owner_user_id=self.user.id,
            experiment=exps[0],
            outcome="confirmed",
            actual_notes="Spoke to 6 shops.",
            problem_confirmed=True,
            willingness_to_pay_confirmed=True,
            participants_count=6,
            contradicting_evidence_notes="3 shops said they prefer free paper calendars.",
        )
        self.db.refresh(opp)
        self.assertEqual(opp.status, "partially_validated")

    def test_cumulative_participant_aggregation_dedup_and_method_isolation(self):
        opp = Opportunity(
            owner_user_id=self.user.id,
            canonical_key="cumulative-interview-test",
            name="Solo Plumber Quoting Tool",
            description="Quick quote builder",
            industry="Local & Traditional Businesses",
            problem_statement="Manual paper quotes take too long",
            proposed_solution="Mobile quote generator",
            opportunity_size="tiny_micro",
            business_model="Low-cost monthly subscription",
        )
        self.db.add(opp)
        self.db.commit()
        self.db.refresh(opp)

        exps = generate_validation_plan(self.db, owner_user_id=self.user.id, opportunity=opp)
        interview_exp = next(e for e in exps if e.experiment_type == "customer_interview")
        landing_exp = next(e for e in exps if e.experiment_type == "landing_page")

        # Unrelated method (landing_page with 40 visitors) must NOT inflate interview count.
        record_validation_result(
            self.db,
            owner_user_id=self.user.id,
            experiment=landing_exp,
            outcome="partially_confirmed",
            actual_notes="40 landing page visitors so far.",
            problem_confirmed=True,
            willingness_to_pay_confirmed=False,
            participants_count=40,
        )

        # Interview batch 1: 2 participants (< 5) -> needs_more_evidence
        r1 = record_validation_result(
            self.db,
            owner_user_id=self.user.id,
            experiment=interview_exp,
            outcome="confirmed",
            actual_notes="Batch 1: 2 plumbers confirmed.",
            problem_confirmed=True,
            willingness_to_pay_confirmed=True,
            participants_count=2,
        )
        self.db.refresh(opp)
        self.assertEqual(opp.status, "needs_more_evidence")

        # Duplicate of batch 1 must NOT inflate total to 4 or 6!
        r1_dup = record_validation_result(
            self.db,
            owner_user_id=self.user.id,
            experiment=interview_exp,
            outcome="confirmed",
            actual_notes="Batch 1: 2 plumbers confirmed.",
            problem_confirmed=True,
            willingness_to_pay_confirmed=True,
            participants_count=2,
        )
        self.assertEqual(r1.id, r1_dup.id)
        self.db.refresh(opp)
        self.assertEqual(opp.status, "needs_more_evidence")

        # Interview batch 2: +2 participants (cumulative = 4 < 5) -> still needs_more_evidence
        record_validation_result(
            self.db,
            owner_user_id=self.user.id,
            experiment=interview_exp,
            outcome="confirmed",
            actual_notes="Batch 2: 2 more plumbers confirmed.",
            problem_confirmed=True,
            willingness_to_pay_confirmed=True,
            participants_count=2,
        )
        self.db.refresh(opp)
        self.assertEqual(opp.status, "needs_more_evidence")

        # Interview batch 3: +2 participants (cumulative = 6 >= 5, no contradictions) -> validated!
        record_validation_result(
            self.db,
            owner_user_id=self.user.id,
            experiment=interview_exp,
            outcome="confirmed",
            actual_notes="Batch 3: 2 more plumbers confirmed.",
            problem_confirmed=True,
            willingness_to_pay_confirmed=True,
            participants_count=2,
        )
        self.db.refresh(opp)
        self.assertEqual(opp.status, "validated")

    def test_adaptive_blueprint_generation_versioning_and_markdown_export(self):
        # Non-software local business should omit irrelevant technical_requirements section
        local_opp = Opportunity(
            owner_user_id=self.user.id,
            canonical_key="local-bakery-catering",
            name="Local Bakery Corporate Catering",
            description="Fresh morning pastry delivery for local offices",
            industry="Local & Traditional Businesses",
            problem_statement="Offices struggle to get reliable morning bakery catering",
            proposed_solution="Scheduled weekly pastry box delivery",
            opportunity_size="small_niche",
            business_model="Recurring local delivery",
        )
        self.db.add(local_opp)
        self.db.commit()
        self.db.refresh(local_opp)

        bp = generate_business_blueprint(self.db, owner_user_id=self.user.id, opportunity=local_opp)
        self.assertEqual(bp.version, 1)
        self.assertNotIn("technical_requirements", bp.sections_json)
        self.assertIn("disclaimer", bp.financial_assumptions_json)

        milestones = self.db.scalars(
            select(BlueprintMilestone).where(BlueprintMilestone.blueprint_id == bp.id)
        ).all()
        self.assertEqual(len(milestones), 5)
        self.assertTrue(all(m.status == "planned" for m in milestones))

        # Editing 1 section increments version and preserves history snapshot
        bp2 = update_blueprint_section(
            self.db,
            blueprint=bp,
            section_key="mvp_scope",
            section_value="Start with 3 local offices on a 2-week paid trial.",
            status="approved",
            change_note="Founder approved MVP scope",
        )
        self.assertEqual(bp2.version, 2)
        self.assertEqual(bp2.status, "approved")
        versions = self.db.scalars(
            select(BlueprintVersion).where(BlueprintVersion.blueprint_id == bp.id)
        ).all()
        self.assertEqual(len(versions), 2)

        md = export_blueprint_markdown(self.db, bp2)
        self.assertIn("# Business Blueprint: Local Bakery Corporate Catering", md)
        self.assertIn("## Execution Roadmap", md)


if __name__ == "__main__":
    unittest.main()
