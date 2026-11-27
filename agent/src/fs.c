/* FTP paths <-> HFS. "/" lists the mounted volumes, "/Vol/Folder/File" is
   "Vol:Folder:File". Names are Mac Roman bytes, passed through unchanged. */
#include "agent.h"
#include <string.h>
#include <stdio.h>
#include <DateTimeUtils.h>
#include <Memory.h>
#include <OSUtils.h>
#include <Script.h>

static const char *kMonths[] = {"Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"};

void FsJoin(const char *cwd, const char *arg, char *out)
{
    char tmp[PATH_MAX_LEN * 2];
    char *parts[64];
    int n = 0;
    if (arg[0] == '/')
        snprintf(tmp, sizeof tmp, "%s", arg);
    else
        snprintf(tmp, sizeof tmp, "%s/%s", cwd, arg);
    char *p = tmp;
    while (*p && n < 64) {
        while (*p == '/') *p++ = 0;
        if (!*p) break;
        char *start = p;
        while (*p && *p != '/') p++;
        if (*p) *p++ = 0;
        if (strcmp(start, ".") == 0 || start[0] == 0) continue;
        if (strcmp(start, "..") == 0) { if (n) n--; continue; }
        parts[n++] = start;
    }
    out[0] = 0;
    size_t len = 0;
    for (int i = 0; i < n; i++) {
        size_t l = strlen(parts[i]);
        if (len + l + 2 >= PATH_MAX_LEN) break;
        out[len++] = '/';
        memcpy(out + len, parts[i], l);
        len += l;
        out[len] = 0;
    }
    if (len == 0) strcpy(out, "/");
}

OSErr FsSpec(const char *ftpPath, FSSpec *spec, int *isRoot)
{
    char hfs[PATH_MAX_LEN + 2];
    Str255 p;
    const char *s = ftpPath;
    *isRoot = 0;
    while (*s == '/') s++;
    if (!*s) { *isRoot = 1; return noErr; }
    size_t n = 0;
    for (; *s && n < PATH_MAX_LEN; s++) {
        if (*s == ':') return bdNamErr; /* not representable in HFS paths */
        hfs[n++] = (*s == '/') ? ':' : *s;
    }
    if (n >= 255) return bdNamErr;
    hfs[n] = 0;
    if (!strchr(hfs, ':')) { hfs[n++] = ':'; hfs[n] = 0; } /* volume itself */
    while (n > 1 && hfs[n - 1] == ':' && strchr(hfs, ':') != hfs + n - 1) hfs[--n] = 0;
    CToP(hfs, p);
    return FSMakeFSSpec(0, 0, p, spec);
}

OSErr FsInfo(const FSSpec *spec, CInfoPBRec *pb)
{
    static Str255 name;
    memcpy(name, spec->name, spec->name[0] + 1);
    memset(pb, 0, sizeof *pb);
    pb->hFileInfo.ioNamePtr = name;
    pb->hFileInfo.ioVRefNum = spec->vRefNum;
    pb->hFileInfo.ioDirID = spec->parID;
    pb->hFileInfo.ioFDirIndex = name[0] ? 0 : -1;
    return PBGetCatInfoSync(pb);
}

OSErr FsDirID(const FSSpec *spec, long *dirID, int *isDir)
{
    CInfoPBRec pb;
    OSErr err;
    if (spec->parID == fsRtParID) { /* the volume itself */
        *dirID = fsRtDirID;
        *isDir = 1;
        return noErr;
    }
    err = FsInfo(spec, &pb);
    if (err) return err;
    *isDir = (pb.hFileInfo.ioFlAttrib & ioDirMask) != 0;
    *dirID = pb.dirInfo.ioDrDirID;
    return noErr;
}

OSErr FsSpecToPath(short vRef, long dirID, ConstStr255Param name, char *out)
{
    char parts[32][64];
    int n = 0;
    CInfoPBRec pb;
    Str255 nm;
    if (name && name[0]) { PToC(name, parts[n]); n++; }
    while (n < 32) {
        memset(&pb, 0, sizeof pb);
        pb.dirInfo.ioNamePtr = nm;
        pb.dirInfo.ioVRefNum = vRef;
        pb.dirInfo.ioDrDirID = dirID;
        pb.dirInfo.ioFDirIndex = -1;
        if (PBGetCatInfoSync(&pb)) return fnfErr;
        PToC(nm, parts[n]);
        n++;
        if (dirID == fsRtDirID) break;
        dirID = pb.dirInfo.ioDrParID;
    }
    out[0] = 0;
    for (int i = n - 1; i >= 0; i--) {
        if (strlen(out) + strlen(parts[i]) + 2 >= PATH_MAX_LEN) return bdNamErr;
        strcat(out, "/");
        strcat(out, parts[i]);
    }
    return noErr;
}

void AppendHandle(Handle h, const char *text, long len)
{
    long old = GetHandleSize(h);
    SetHandleSize(h, old + len);
    if (MemError() == noErr) BlockMoveData(text, *h + old, len);
}

void MacDateString(unsigned long secs, int mlsd, char *out)
{
    DateTimeRec d;
    SecondsToDate(secs, &d);
    if (mlsd)
        sprintf(out, "%04d%02d%02d%02d%02d%02d", d.year, d.month, d.day, d.hour, d.minute, d.second);
    else
        sprintf(out, "%s %2d %5d", kMonths[(d.month + 11) % 12], d.day, d.year);
}

static void ListLine(Handle h, int style, const char *name, int isDir, OSType type, OSType creator,
                     long dataLen, long rsrcLen, unsigned long modified)
{
    char line[512], date[32];
    char t[5], c[5];
    if (style == 2) {
        sprintf(line, "%s\r\n", name);
    } else if (style == 1) {
        MacDateString(modified, 1, date);
        if (isDir) {
            sprintf(line, "type=dir;modify=%s; %s\r\n", date, name);
        } else {
            memcpy(t, &type, 4); t[4] = 0;
            memcpy(c, &creator, 4); c[4] = 0;
            for (int i = 0; i < 4; i++) { if ((unsigned char)t[i] < 32 || t[i] == ';') t[i] = '?';
                                          if ((unsigned char)c[i] < 32 || c[i] == ';') c[i] = '?'; }
            sprintf(line, "type=file;size=%ld;x.rsrc=%ld;x.type=%s;x.creator=%s;modify=%s; %s\r\n",
                    dataLen, rsrcLen, t, c, date, name);
        }
    } else {
        MacDateString(modified, 0, date);
        if (isDir) {
            sprintf(line, "drwxr-xr-x 1 mac  mac  %10d %s %s\r\n", 0, date, name);
        } else {
            memcpy(t, &type, 4); t[4] = 0;
            memcpy(c, &creator, 4); c[4] = 0;
            for (int i = 0; i < 4; i++) { if ((unsigned char)t[i] <= 32) t[i] = '_';
                                          if ((unsigned char)c[i] <= 32) c[i] = '_'; }
            sprintf(line, "-rw-r--r-- 1 %s %s %10ld %s %s\r\n", t, c, dataLen, date, name);
        }
    }
    AppendHandle(h, line, strlen(line));
}

OSErr FsListing(const char *ftpPath, int style, Handle h)
{
    FSSpec spec;
    int isRoot, isDir;
    long dirID;
    OSErr err = FsSpec(ftpPath, &spec, &isRoot);
    Str255 name;
    char cname[256];
    if (isRoot) {
        HParamBlockRec vpb;
        for (short index = 1;; index++) {
            memset(&vpb, 0, sizeof vpb);
            vpb.volumeParam.ioNamePtr = name;
            vpb.volumeParam.ioVolIndex = index;
            if (PBHGetVInfoSync(&vpb)) break;
            PToC(name, cname);
            ListLine(h, style, cname, 1, 0, 0, 0, 0, vpb.volumeParam.ioVLsMod);
        }
        return noErr;
    }
    if (err) return err;
    err = FsDirID(&spec, &dirID, &isDir);
    if (err) return err;
    if (!isDir) { /* LIST of a single file */
        CInfoPBRec pb;
        err = FsInfo(&spec, &pb);
        if (err) return err;
        PToC(spec.name, cname);
        ListLine(h, style, cname, 0, pb.hFileInfo.ioFlFndrInfo.fdType,
                 pb.hFileInfo.ioFlFndrInfo.fdCreator, pb.hFileInfo.ioFlLgLen,
                 pb.hFileInfo.ioFlRLgLen, pb.hFileInfo.ioFlMdDat);
        return noErr;
    }
    for (short index = 1;; index++) {
        CInfoPBRec pb;
        memset(&pb, 0, sizeof pb);
        pb.hFileInfo.ioNamePtr = name;
        pb.hFileInfo.ioVRefNum = spec.vRefNum;
        pb.hFileInfo.ioDirID = dirID;
        pb.hFileInfo.ioFDirIndex = index;
        if (PBGetCatInfoSync(&pb)) break;
        PToC(name, cname);
        if (pb.hFileInfo.ioFlAttrib & ioDirMask)
            ListLine(h, style, cname, 1, 0, 0, 0, 0, pb.dirInfo.ioDrMdDat);
        else
            ListLine(h, style, cname, 0, pb.hFileInfo.ioFlFndrInfo.fdType,
                     pb.hFileInfo.ioFlFndrInfo.fdCreator, pb.hFileInfo.ioFlLgLen,
                     pb.hFileInfo.ioFlRLgLen, pb.hFileInfo.ioFlMdDat);
    }
    return noErr;
}

const char *FsErr(OSErr err)
{
    switch (err) {
    case fnfErr: return "No such file or directory";
    case dirNFErr: return "Folder not found";
    case nsvErr: return "No such volume";
    case bdNamErr: return "Bad name";
    case dupFNErr: return "Already exists";
    case fBsyErr: return "File busy";
    case opWrErr: return "File already open for writing";
    case wPrErr: return "Volume locked";
    case vLckdErr: return "Volume locked";
    case fLckdErr: return "File locked";
    case permErr: return "Permission denied";
    case dskFulErr: return "Disk full";
    case afpAccessDenied: return "Access denied";
    default: return "File system error";
    }
}
