"""OCP 7.x names static methods X_s(); OCP 8.x drops the suffix. Add the *_s alias where missing."""
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool
from OCP.TopoDS import TopoDS
from OCP.TDataStd import TDataStd_Name
from OCP.BRep import BRep_Tool
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepTools import BRepTools
from OCP.BRepGProp import BRepGProp
from OCP.TopExp import TopExp
for cls, names in ((XCAFApp_Application, ["GetApplication"]), (XCAFDoc_DocumentTool, ["ShapeTool", "ColorTool"]),
                   (XCAFDoc_ShapeTool, ["GetShape"]), (TopoDS, ["Solid", "Face", "Edge", "Vertex"]),
                   (TDataStd_Name, ["GetID"]), (BRep_Tool, ["Triangulation", "Pnt"]), (TopExp, ["MapShapesAndAncestors"]),
                   (BRepBndLib, ["Add", "AddOptimal"]), (BRepTools, ["UVBounds"]), (BRepGProp, ["SurfaceProperties"])):
    for n in names:
        if not hasattr(cls, n + "_s") and hasattr(cls, n):
            setattr(cls, n + "_s", staticmethod(getattr(cls, n)))
