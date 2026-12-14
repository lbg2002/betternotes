// SPDX-License-Identifier: GPL-3.0-or-later
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import {capture, valid, restore, chooseMonitor} from './geometry.js';

const APP = 'com.github.paperhead.BetterNotes';
const BRIDGE = 'io.github.lbg2002.PinPlanDesktop';
const ACTION = 'pinplan-desktop';
const POSITIONS = 'desktop-window-positions';
const ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const PATH = /^\/com\/github\/paperhead\/BetterNotes\/window\/\d+$/;
const ROLES = new Set(['expanded', 'ball', 'pill']);

export default class PinPlanDesktop extends Extension {
    enable() {
        this._active = true;
        this._owner = null;
        this._pid = 0;
        this._windows = new Map();
        this._monitors = [];
        this._monitorEpoch = 0;
        this._monitorsReady = false;
        this._saveId = 0;
        this._dirty = false;
        this._settings = new Gio.Settings({schema_id: APP});
        try {
            const data = JSON.parse(this._settings.get_string(POSITIONS));
            this._positions = Object.assign(Object.create(null),
                data && typeof data === 'object' && !Array.isArray(data) ? data : {});
        } catch { this._positions = Object.create(null); }
        this._mapId = global.window_manager.connect('map', (_wm, actor) =>
            this._consider(actor.meta_window));
        this._createdId = global.display.connect('window-created', (_d, win) =>
            this._consider(win));
        this._monitorId = Main.layoutManager.connect('monitors-changed', () => this._refreshMonitors());
        this._refreshMonitors();
        this._watch = Gio.bus_watch_name(Gio.BusType.SESSION, APP,
            Gio.BusNameWatcherFlags.NONE, (_conn, _name, owner) => this._appAppeared(owner),
            () => this._appGone());
        // Presence only; deliberately no exported window-control methods.
        this._name = Gio.bus_own_name(Gio.BusType.SESSION, BRIDGE,
            Gio.BusNameOwnerFlags.NONE, null, null, null);
    }

    _appAppeared(owner) {
        this._appGone();
        this._owner = owner;
        Gio.DBus.session.call('org.freedesktop.DBus', '/org/freedesktop/DBus',
            'org.freedesktop.DBus', 'GetConnectionUnixProcessID',
            new GLib.Variant('(s)', [owner]), new GLib.VariantType('(u)'),
            Gio.DBusCallFlags.NONE, 1500, null, (conn, result) => {
                try {
                    const [pid] = conn.call_finish(result).deepUnpack();
                    if (!this._active || this._owner !== owner) return;
                    this._pid = pid;
                    for (const actor of global.get_window_actors()) this._consider(actor.meta_window);
                } catch (e) { if (this._active) console.debug('PinPlan identity unavailable: '+e.message); }
            });
    }

    _appGone() {
        this._owner = null;
        this._pid = 0;
        for (const win of [...this._windows.keys()]) this._forget(win, false);
    }

    _consider(win) {
        if (!this._active || !this._pid || !win || this._windows.has(win)) return;
        if (win.get_client_type() !== Meta.WindowClientType.WAYLAND ||
            win.get_pid() !== this._pid || win.get_window_type() !== Meta.WindowType.NORMAL) return;
        // GTK metadata can arrive after window-created; listen only to the
        // authenticated process's own windows, never all desktop windows.
        const item = {signals: [], group: null, actions: [], key: null, restoreId: 0,
            settleId: 0, originalAbove: win.is_above(),
            originalSticky: win.is_on_all_workspaces(), applied: false, restoring: false};
        this._windows.set(win,item);
        const on = (signal, cb) => item.signals.push(win.connect(signal,cb));
        on('unmanaged', () => this._forget(win,false));
        on('notify::gtk-window-object-path', () => this._attach(win,item));
        on('notify::gtk-application-id', () => this._attach(win,item));
        on('notify::gtk-unique-bus-name', () => this._attach(win,item));
        on('shown', () => { this._attach(win,item); if(item.key) this._queueRestore(win,item); });
        this._attach(win,item);
    }

    _attach(win,item) {
        if (item.group || !this._active || this._windows.get(win)!==item) return;
        const path = win.get_gtk_window_object_path();
        if (win.get_gtk_application_id() !== APP || win.get_gtk_unique_bus_name() !== this._owner ||
            !PATH.test(path || '') || win.get_pid() !== this._pid) return;
        item.group = Gio.DBusActionGroup.get(Gio.DBus.session,this._owner,path);
        const update = () => this._apply(win,item);
        item.actions.push(item.group.connect('action-added', (_g,name) => {if(name===ACTION) update();}));
        item.actions.push(item.group.connect('action-state-changed', (_g,name) => {if(name===ACTION) update();}));
        item.actions.push(item.group.connect('action-removed', (_g,name) => {
            if(name===ACTION) this._release(win,item);
        }));
        item.group.list_actions(); // initiate asynchronous action discovery
        update();
    }

    _apply(win,item) {
        if (!this._active || this._windows.get(win)!==item || !item.group.has_action(ACTION)) return;
        const state = item.group.get_action_state(ACTION);
        if (!state || state.get_type_string() !== '(ssbb)') return;
        const [id,role,above,sticky] = state.deepUnpack();
        if (!ID.test(id) || !ROLES.has(role)) return;
        if (item.key && item.key !== id+':'+role) return; // immutable identity
        const first = !item.key;
        item.key = id+':'+role;
        item.applied = true;
        if (above || role!=='expanded') { if(!win.is_above()) win.make_above(); }
        else if(win.is_above()) win.unmake_above();
        if (sticky) { if(!win.is_on_all_workspaces()) win.stick(); }
        else if(win.is_on_all_workspaces() && !win.is_always_on_all_workspaces()) win.unstick();
        if(first) {
            item.signals.push(win.connect('position-changed',()=>this._capture(win,item)));
            item.signals.push(win.connect('size-changed',()=>this._capture(win,item)));
            this._queueRestore(win,item);
        }
    }

    _refreshMonitors() {
        const epoch = ++this._monitorEpoch;
        this._monitorsReady = false;
        for(const item of this._windows.values()) if(item.key) item.restoring=true;
        // Geometry fallback works even if DisplayConfig is temporarily unavailable.
        this._monitors = Array.from({length: global.display.get_n_monitors()},(_,index)=>{
            const g=global.display.get_monitor_geometry(index);
            return {index,key:'geometry:'+g.x+','+g.y+','+g.width+','+g.height,x:g.x,y:g.y};
        });
        Gio.DBus.session.call('org.gnome.Mutter.DisplayConfig','/org/gnome/Mutter/DisplayConfig',
            'org.gnome.Mutter.DisplayConfig','GetCurrentState',null,null,
            Gio.DBusCallFlags.NONE,1500,null,(conn,result)=>{
                if(!this._active || epoch!==this._monitorEpoch) return;
                try {
                    const [, , logical] = conn.call_finish(result).deepUnpack();
                    for(const [x,y,_scale,_transform,_primary,specs] of logical) {
                        const monitor=this._monitors.find(m=>m.x===x&&m.y===y);
                        if(monitor && specs.length) monitor.key='connector:'+specs.map(s=>s[0]).sort().join('+');
                    }
                } catch(e) { console.debug('PinPlan monitor identities unavailable: '+e.message); }
                this._monitorsReady=true;
                for(const [win,item] of this._windows) if(item.key) this._queueRestore(win,item);
            });
    }

    _queueRestore(win,item) {
        if (!item.key || item.restoreId || !this._active) return;
        item.restoring=true;
        if(!this._monitorsReady) return;
        item.restoreId=GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE,()=>{
            item.restoreId=0;
            if(!this._active || this._windows.get(win)!==item) return GLib.SOURCE_REMOVE;
            if(!this._monitorsReady) return GLib.SOURCE_REMOVE;
            const [id,role]=item.key.split(':');
            // On the first collapse, use the editor's saved monitor and relative
            // position; subsequent launches restore each shape independently.
            const own=this._positions[item.key];
            const saved=valid(own) ? own : (role==='expanded' ?
                (this._positions[id+':ball'] ?? this._positions[id+':pill']) :
                this._positions[id+':expanded']);
            if(valid(saved) && this._monitors.length && !win.is_maximized() && !win.is_fullscreen()) {
                const i=chooseMonitor(saved,this._monitors,global.display.get_primary_monitor());
                if(i>=0) {
                    if(win.get_monitor()!==i) win.move_to_monitor(i);
                    const area=win.get_work_area_for_monitor(i),rect=win.get_frame_rect();
                    const p=restore(saved,area,rect);
                    win.move_frame(false,p.x,p.y);
                }
            }
            if(item.settleId) GLib.source_remove(item.settleId);
            item.settleId=GLib.timeout_add(GLib.PRIORITY_DEFAULT,250,()=>{
                item.settleId=0;
                if(!this._monitorsReady) return GLib.SOURCE_REMOVE;
                item.restoring=false;
                if(!valid(this._positions[item.key])) this._capture(win,item);
                return GLib.SOURCE_REMOVE;
            });
            return GLib.SOURCE_REMOVE;
        });
    }

    _capture(win,item) {
        if(!this._active || !this._monitorsReady || !item.key || item.restoring || win.is_maximized() || win.is_fullscreen()) return;
        const monitor=this._monitors.find(m=>m.index===win.get_monitor());
        if(!monitor) return;
        const rect=win.get_frame_rect(),area=win.get_work_area_for_monitor(monitor.index);
        if(rect.width<=0 || rect.height<=0 || area.width<=0 || area.height<=0) return;
        const value=capture(rect,area,monitor.key);
        if(JSON.stringify(value)===JSON.stringify(this._positions[item.key])) return;
        this._positions[item.key]=value;
        this._dirty=true;
        if(this._saveId) GLib.source_remove(this._saveId);
        this._saveId=GLib.timeout_add(GLib.PRIORITY_DEFAULT,400,()=>{
            this._saveId=0; this._flush(); return GLib.SOURCE_REMOVE;
        });
    }

    _flush() {
        if(!this._dirty || !this._settings) return;
        // Bound local metadata; no note text or titles are recorded.
        const entries=Object.entries(this._positions).filter(([k,v])=>valid(v)&&/^[0-9a-f-]+:(expanded|ball|pill)$/i.test(k));
        this._settings.set_string(POSITIONS,JSON.stringify(Object.fromEntries(entries.slice(-3000))));
        this._dirty=false;
    }

    _release(win,item) {
        if(item.restoreId) { GLib.source_remove(item.restoreId); item.restoreId=0; }
        if(item.settleId) { GLib.source_remove(item.settleId); item.settleId=0; }
        if(item.applied) {
            if(item.originalAbove) win.make_above(); else win.unmake_above();
            if(item.originalSticky) win.stick();
            else if(!win.is_always_on_all_workspaces()) win.unstick();
        }
        item.applied=false;
        item.key=null;
    }

    _forget(win,restorePolicy) {
        const item=this._windows.get(win);
        if(!item) return;
        this._windows.delete(win);
        for(const id of [item.restoreId,item.settleId]) if(id) GLib.source_remove(id);
        item.restoreId=0; item.settleId=0;
        for(const id of item.signals) win.disconnect(id);
        if(item.group) for(const id of item.actions) item.group.disconnect(id);
        if(restorePolicy) this._release(win,item);
    }

    disable() {
        this._active=false;
        Gio.bus_unwatch_name(this._watch);
        Gio.bus_unown_name(this._name);
        global.window_manager.disconnect(this._mapId);
        global.display.disconnect(this._createdId);
        Main.layoutManager.disconnect(this._monitorId);
        for(const win of [...this._windows.keys()]) this._forget(win,true);
        if(this._saveId) GLib.source_remove(this._saveId);
        this._saveId=0;
        this._flush();
        this._settings=null;
        this._owner=null;
        this._pid=0;
    }
}
