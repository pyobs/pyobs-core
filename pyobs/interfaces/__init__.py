"""
Using interface, a :class:`~pyobs.modules.Module` signals another one, what functionality it provides for remote
procedure calls. The base class for all interfaces in *pyobs* is:

.. autoclass:: pyobs.interfaces.Interface
   :members:

Modules need to implement the required interfaces. For instance, if a module operates a camera, it probably should
implement :class:`~pyobs.interfaces.ICamera`.
"""

__title__ = "Interfaces"

from ..utils.enums import OffsetFrame
from .IAbortable import IAbortable
from .IAcquisition import AcquisitionAttempt, AcquisitionResult, AcquisitionState, IAcquisition
from .IAutoFocus import AutoFocusPoint, AutoFocusResult, AutoFocusState, IAutoFocus
from .IAutoGuiding import GuidingState, IAutoGuiding
from .IAutonomous import IAutonomous
from .IBinning import Binning, BinningCapabilities, BinningState, IBinning
from .ICalibrate import ICalibrate
from .ICamera import ICamera
from .ICloudCover import CloudCoverState, ICloudCover
from .IConfig import ConfigCapabilities, ConfigScalar, ConfigValue, IConfig
from .ICooling import CoolingState, ICooling
from .IData import IData
from .IDataPipeline import DataPipelineCapabilities, DataPipelineState, IDataPipeline
from .IDataSequence import DataSequenceState, IDataSequence
from .IDataStack import DataStackState, IDataStack
from .IDome import IDome
from .IExposure import ExposureState, IExposure
from .IExposureTime import ExposureTimeState, IExposureTime
from .IFilters import FiltersCapabilities, FilterState, IFilters
from .IFitsHeaderAfter import IFitsHeaderAfter
from .IFitsHeaderBefore import FitsHeaderEntry, IFitsHeaderBefore
from .IFlatField import FlatFieldCapabilities, IFlatField
from .IFocuser import FocuserState, IFocuser
from .IFocusModel import IFocusModel, OptimalFocusState
from .IGain import GainCapabilities, GainDevice, GainState, IGain
from .IHandover import HandoverDevice, HandoverDeviceStatus, HandoverState, HandoverStatus, IHandover
from .IImageFormat import IImageFormat, ImageFormatCapabilities, ImageFormatState
from .IImageType import IImageType, ImageTypeState
from .IMode import IMode, ModeCapabilities, ModeState
from .IModule import IModule, ModuleCapabilities, ModuleLocation
from .IMotion import DeviceMotionStatus, IMotion, MotionState
from .IMultiFiber import IMultiFiber, MultiFiberCapabilities, MultiFiberState
from .interface import Interface
from .IOffsetsAltAz import AltAzOffsetState, IOffsetsAltAz
from .IOffsetsRaDec import IOffsetsRaDec, RaDecOffsetState
from .IPointingAltAz import AltAzState, IPointingAltAz
from .IPointingBody import IPointingBody
from .IPointingHeliocentricPolar import HeliocentricPolarState, IPointingHeliocentricPolar
from .IPointingHeliographicStonyhurst import HeliographicStonyhurstState, IPointingHeliographicStonyhurst
from .IPointingHelioprojective import HelioprojectiveState, IPointingHelioprojective
from .IPointingOrbitalElements import IPointingOrbitalElements, OrbitalElements
from .IPointingRaDec import IPointingRaDec, RaDecState
from .IPointingSeries import IPointingSeries
from .IPushNotifications import IPushNotifications, PushNotificationType
from .IReady import IReady, ReadyState
from .IResettable import IResettable, default_reset
from .IRobotic import IRobotic, RoboticState, RoboticTask
from .IRoboticScheduler import IRoboticScheduler, SchedulerState
from .IRoof import IRoof
from .IRotation import IRotation, RotationState
from .IRunnable import IRunnable
from .IRunning import IRunning, RunningState
from .IScriptRunner import IScriptRunner
from .ISpectrograph import ISpectrograph
from .IStartStop import IStartStop
from .IStructuredConfig import ConfigAppliedState, ConfigChoice, ConfigFieldSchema, ConfigSchema, IStructuredConfig
from .ISyncTarget import ISyncTarget
from .ITelescope import ITelescope
from .ITemperatures import ITemperatures, SensorReading, TemperaturesState
from .ITrackingMode import ITrackingMode, TrackingMode, TrackingModeCapabilities, TrackingModeState
from .ITrackingRate import ITrackingRate, TrackingRateCapabilities, TrackingRateState
from .IVideo import IVideo, VideoCapabilities
from .IWeather import IWeather, WeatherSensorReading, WeatherState
from .IWindow import IWindow, WindowCapabilities, WindowState

__all__ = [
    "IAbortable",
    "AcquisitionResult",
    "AcquisitionAttempt",
    "AcquisitionState",
    "OffsetFrame",
    "IAcquisition",
    "IAutoFocus",
    "AutoFocusResult",
    "AutoFocusPoint",
    "AutoFocusState",
    "IAutoGuiding",
    "GuidingState",
    "IAutonomous",
    "Binning",
    "IBinning",
    "BinningCapabilities",
    "BinningState",
    "ICalibrate",
    "ICamera",
    "ICloudCover",
    "CloudCoverState",
    "IConfig",
    "ConfigCapabilities",
    "ConfigScalar",
    "ConfigValue",
    "ICooling",
    "CoolingState",
    "IDataPipeline",
    "DataPipelineState",
    "DataPipelineCapabilities",
    "IDataSequence",
    "DataSequenceState",
    "IDataStack",
    "DataStackState",
    "IDome",
    "IExposure",
    "ExposureState",
    "IExposureTime",
    "ExposureTimeState",
    "IFilters",
    "FiltersCapabilities",
    "FilterState",
    "FitsHeaderEntry",
    "IFitsHeaderAfter",
    "IFitsHeaderBefore",
    "IFlatField",
    "FlatFieldCapabilities",
    "IFocusModel",
    "OptimalFocusState",
    "IFocuser",
    "FocuserState",
    "IGain",
    "GainState",
    "GainCapabilities",
    "GainDevice",
    "IHandover",
    "HandoverDevice",
    "HandoverDeviceStatus",
    "HandoverState",
    "HandoverStatus",
    "IImageFormat",
    "ImageFormatCapabilities",
    "ImageFormatState",
    "IData",
    "IImageType",
    "ImageTypeState",
    "IMode",
    "ModeCapabilities",
    "ModeState",
    "IModule",
    "ModuleCapabilities",
    "ModuleLocation",
    "IMotion",
    "DeviceMotionStatus",
    "MotionState",
    "IMultiFiber",
    "MultiFiberCapabilities",
    "MultiFiberState",
    "IPointingAltAz",
    "AltAzState",
    "IPointingBody",
    "IPointingHeliocentricPolar",
    "HeliocentricPolarState",
    "IPointingHeliographicStonyhurst",
    "HeliographicStonyhurstState",
    "IPointingHelioprojective",
    "HelioprojectiveState",
    "IPointingOrbitalElements",
    "OrbitalElements",
    "IPointingRaDec",
    "RaDecState",
    "IPointingSeries",
    "IPushNotifications",
    "PushNotificationType",
    "IReady",
    "ReadyState",
    "IResettable",
    "default_reset",
    "IRobotic",
    "RoboticTask",
    "RoboticState",
    "IRoboticScheduler",
    "SchedulerState",
    "IRoof",
    "IRotation",
    "RotationState",
    "IRunnable",
    "IRunning",
    "RunningState",
    "IScriptRunner",
    "IStartStop",
    "IStructuredConfig",
    "ConfigAppliedState",
    "ConfigSchema",
    "ConfigFieldSchema",
    "ConfigChoice",
    "ISyncTarget",
    "ITelescope",
    "ITemperatures",
    "SensorReading",
    "TemperaturesState",
    "ITrackingMode",
    "TrackingMode",
    "TrackingModeState",
    "TrackingModeCapabilities",
    "ITrackingRate",
    "TrackingRateState",
    "TrackingRateCapabilities",
    "IOffsetsAltAz",
    "AltAzOffsetState",
    "IOffsetsRaDec",
    "RaDecOffsetState",
    "ISpectrograph",
    "IVideo",
    "VideoCapabilities",
    "IWeather",
    "WeatherState",
    "WeatherSensorReading",
    "IWindow",
    "WindowCapabilities",
    "WindowState",
    "Interface",
]
