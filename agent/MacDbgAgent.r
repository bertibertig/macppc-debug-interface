#include "Processes.r"
#include "MacTypes.r"

resource 'vers' (1) {
    0x00, 0x30, development, 0x00, verUS,
    "0.3.0",
    "0.3.0, macppc-debug-interface"
};

resource 'SIZE' (-1) {
    reserved,
    acceptSuspendResumeEvents,
    reserved,
    canBackground,
    doesActivateOnFGSwitch,
    backgroundAndForeground,
    dontGetFrontClicks,
    ignoreChildDiedEvents,
    is32BitCompatible,
    isHighLevelEventAware,
    localAndRemoteHLEvents,
    notStationeryAware,
    dontUseTextEditServices,
    reserved,
    reserved,
    reserved,
    2048 * 1024,
    1024 * 1024
};
