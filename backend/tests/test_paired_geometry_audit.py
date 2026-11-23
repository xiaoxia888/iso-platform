import unittest
from types import SimpleNamespace as Record
from app.services.paired_inputs import geometry_alignment


class PairedGeometryAuditTests(unittest.TestCase):
    def audit(self, points, segments):
        parts=[Record(kind='olet',reference=str(i)) for i in range(len(points))]
        sheet=Record(number=1,hits=[Record(reference=str(i),point=p) for i,p in enumerate(points)],plot=Record(segments=segments))
        # A material-only continuation sheet is valid and has no HIT points.
        continuation=Record(number=2,hits=[],plot=Record(segments=[]))
        return geometry_alignment(Record(components=parts),[sheet,continuation])

    def test_native_hit_rounding_and_material_only_pages_are_allowed(self):
        result=self.audit([(10,10.2),(20,10),(30,9.9)], [((0,10),(40,10))])
        self.assertEqual(result['off_geometry'],0)
        self.assertFalse(result['suspect'])
        self.assertEqual(result['pages'][1]['checked'],0)

    def test_multiple_unaligned_anchors_warn_without_inventing_locations(self):
        result=self.audit([(10,10),(20,10),(10,30),(20,30),(30,30)], [((0,10),(40,10))])
        self.assertTrue(result['suspect'])
        self.assertEqual((result['checked'],result['off_geometry']),(5,3))
        self.assertFalse(self.audit([(0,30),(10,30)],[])['suspect'])
