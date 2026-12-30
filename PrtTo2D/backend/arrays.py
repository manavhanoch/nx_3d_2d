try:   # OCP 8 / OCCT 8
    from OCP.collections import HArray1_gp_Pnt as HPnt, Array1_gp_Pnt as Pnt1, Array2_gp_Pnt as Pnt2, Array1_double as Real1, Array2_double as Real2, Array1_int as Int1
except ImportError:   # OCP 7
    from OCP.TColgp import TColgp_HArray1OfPnt as HPnt, TColgp_Array1OfPnt as Pnt1, TColgp_Array2OfPnt as Pnt2
    from OCP.TColStd import TColStd_Array1OfReal as Real1, TColStd_Array2OfReal as Real2, TColStd_Array1OfInteger as Int1
