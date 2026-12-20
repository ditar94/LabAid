/**
 * Text of the in-app user guide shown on the Help page, grouped by topic. Articles with a role
 * badge are shown as meant for admins or supervisors.
 */

export type RoleBadge = "admin" | "supervisor";

export interface GuideArticle {
  id: string;
  title: string;
  role?: RoleBadge;
  body: string;
}

export interface GuideCategory {
  id: string;
  title: string;
  articles: GuideArticle[];
}

export const GUIDE_CONTENT: GuideCategory[] = [
  {
    id: "getting-started",
    title: "Getting Started",
    articles: [
      {
        id: "first-login",
        title: "How to Log In for the First Time",
        body: `When your account is created by a Lab Admin, you'll receive an email invitation with a link to set your password.

1. Click the link in the invitation email.
2. Choose a secure password — at least 10 characters with uppercase, lowercase, and a number.
3. After setting your password, you'll be able to log in from the login screen.

If your lab uses SSO (Single Sign-On), you'll sign in with your organization's credentials instead — no separate LabAid password is needed.

If you forget your password, click "Forgot password?" on the login screen to reset it yourself, or ask your Lab Admin to send a reset link from the Users page.`,
      },
      {
        id: "navigating",
        title: "How to Navigate the App",
        body: `On desktop, use the sidebar on the left to switch between pages. The available sections depend on your role.

On mobile, the sidebar collapses behind a menu button. Tap the menu icon in the top left to open it.

Main sections available to all users:
• Dashboard — Stats, alerts, and pending items at a glance
• Scan / Search — Scan barcodes or search to perform actions on lots
• Reagents — Browse all antibodies, IVD kits and their lots
• Supplies — Gloves, tips, tubes, buffers and other consumables (unless an Admin turned it off)
• Storage — Manage physical storage racks and vial locations (unless an Admin turned it off)
• Orders — What the lab has asked for, approved, ordered and received
• Cocktails — Manage cocktail recipes and prepared lots (if enabled by an Admin)
• Audit Log — Review every action taken in your lab
• Reports — Generate and export compliance reports
• Support — This guide, and how to reach LabAid support

Additional sections for Supervisors and Admins (under Admin in the sidebar):
• Users — See who is in the lab (Admins can also add and manage accounts)
• Support — Also holds the lab's support tickets
• Fluorochromes — Manage fluorochrome names and colors

Admin-only sections:
• Settings — Configure lab-wide preferences
• Billing — Manage your subscription (non-demo labs)

If you work in more than one lab or site, a "Switch lab" menu appears under your name at the top of the sidebar.

At the bottom of the sidebar you'll find:
• A theme toggle button — cycles through Light, Dark, and System (matches your device theme)
• A "More options" button (...) — opens a menu with "Change Password"
• A Sign Out button`,
      },
      {
        id: "understanding-roles",
        title: "How Roles Work",
        body: `Each user is assigned one role that determines what they can do.

Read Only — Can view the dashboard, inventory, audit log, and reports. Cannot make changes. Good for compliance officers or auditors.

Tech — The standard daily-use role. Can scan barcodes, receive lots, open and deplete vials, move vials between storage locations, count stock, use and receive supplies, request orders, and prepare and deplete cocktail lots. When a Tech scans a reagent the lab doesn't have yet, the new lot is sent to a Supervisor or Admin for review.

Supervisor — Everything a Tech can do, plus add reagents, supplies and storage units, approve or fail QC, upload lot documents, approve lot requests and orders, archive lots, deplete an entire lot at once, correct a lot number or expiration date after QC approval, create and edit cocktails, manage fluorochrome colors, see the Spend report, and open support tickets. Supervisors can also see the Users page.

Lab Admin — Full control within the lab. Everything a Supervisor can do, plus create and manage users, change lab settings, manage billing, delete storage units, see the Admin Activity report, and turn support access on or off.`,
      },
    ],
  },
  {
    id: "scanning",
    title: "Scanning & Daily Workflows",
    articles: [
      {
        id: "scan-lookup",
        title: "How to Look Up a Lot",
        body: `Go to the Scan / Search page.

Option A — Scan a barcode:
1. Tap "Camera Scan" to open the barcode scanner.
2. Point your camera at the barcode. The scanner reads it automatically.
3. The lot details appear if the barcode matches an existing lot.

Option B — Search manually:
1. Type a lot number, vendor barcode, or antibody name into the search field.
2. Press Enter or tap "Go."
3. If a single lot matches, its details load directly. If multiple antibodies match, you'll see a list of results to choose from.

After a successful lookup you'll see:
• The antibody name, lot number, expiration date, and QC status
• A "Current" or "New" badge showing whether this lot should be used first (FEFO order)
• Vial counts (sealed and opened)
• Action buttons: Receive More, Store Open Vial and Deplete
• All storage containers where this lot's vials are located (displayed as grids below the lot details). Tap a vial in a grid to open it.`,
      },
      {
        id: "receive-vials",
        title: "How to Receive Vials into Inventory",
        body: `Receiving adds new sealed vials from a shipment into your inventory.

From the Scan page, after looking up or registering a lot:
1. Tap "Receive More."
2. Enter the quantity of vials you're receiving (1–100).
3. Optionally, select a storage container from the dropdown to place the vials immediately.
4. Tap "Receive Vials."

If you select a storage container and the quantity exceeds available slots, you have two options:
• Split — Choose a second container. The overflow vials go there.
• Receive all to Temp Storage — All vials go to temporary storage. You can move them to permanent racks later from the Storage page.

If you skip selecting a container entirely, all received vials go to temporary storage by default.

Tip: If you see a "Temp Storage" alert on the Dashboard, it means vials are waiting to be placed in a permanent rack.`,
      },
      {
        id: "open-vial",
        title: "How to Open / Use a Vial",
        body: `Opening marks a sealed vial as "opened" — meaning it's now in use.

1. Look up the lot on the Scan / Search page. Its storage grids appear below the lot details. (You can also start from the Storage page.)
2. Tap the sealed vial you're taking. The lot's vials are highlighted in the grid.
3. Check the details in the dialog and tap "Open Vial" (or "Open Anyway" after a warning).

If your lab doesn't track storage locations, there's no grid: look up the lot and tap "Open Vial" under the lot details instead ("Use Vial" in labs that count sealed vials only).

Some lots need a second look first:
• Awaiting QC — You can still open a vial, but you're asked for a reason. The reason is kept in the audit log.
• Expired — You're asked to confirm before opening.
• Failed QC — Vials from a lot that failed QC can't be opened.

If the antibody has a stability period, LabAid works out when the open vial expires. After that date, the vial should be depleted.

Use older lots first: if an older lot of the same antibody is still in stock, the dialog says so, so nothing expires unused. On the Scan page, the "Current" badge marks the lot to use now and "New" marks a newer lot waiting its turn.`,
      },
      {
        id: "deplete-vials",
        title: "How to Deplete Vials",
        body: `Depleting marks vials as fully used up and removes them from active counts.

From the Scan page, after looking up a lot:
1. Tap "Deplete."
2. You'll see a list of opened vials. Select the ones you want to deplete using the checkboxes.
3. Tap "Deplete Selected (N)."

Shortcut options:
• "Deplete All (N)" — Depletes every opened vial in the lot at once.
• "Deplete Entire Lot (N)" — (Supervisors and Admins) Depletes all vials, including sealed ones. Useful for discarding an entire shipment.

You can also deplete vials from the Reagents page:
1. Go to Reagents and expand the antibody.
2. Find the lot, open its actions menu (⋯) and choose "Deplete."
3. Choose "Deplete Opened" or "Deplete All."

A confirmation prompt appears before any deplete action is finalized.`,
      },
      {
        id: "store-open-vial",
        title: "How to Store an Open Vial",
        body: `If you have opened vials that aren't currently in a storage location, you can assign them to a rack.

From the Scan page, after looking up a lot with unplaced opened vials:
1. Tap "Store Open Vial."
2. Select which opened vial to place (the list shows vial ID, opened date, and expiration).
3. Choose a storage unit from the dropdown.
4. Click an empty cell in the grid to select the destination.
5. Tap "Confirm Store."

The vial is now tracked in that storage location. You can see it in the storage grid by going to the Storage page or by looking up the lot again on the Scan page.`,
      },
      {
        id: "register-new-lot",
        title: "How to Register a New Lot",
        body: `When you scan a barcode that doesn't match any existing lot, LabAid offers to register it.

If the barcode is in GS1 format, the system automatically extracts:
• Lot number
• Expiration date
• Product code (GTIN)
• The GTIN is looked up in the FDA GUDID database to suggest vendor, catalog number, and designation

Step-by-step:
1. Scan or enter the barcode on the Scan page.
2. If no lot is found, a registration form appears.
3. If an existing reagent matches (by catalog number), it's pre-selected. Otherwise, you'll need to pick one or create a new one.
4. Fill in or confirm the lot number, expiration date, and quantity. The expiration date is required; if the vial has none printed, tick "No expiry printed".
5. Optionally select a storage unit for the received vials.
6. Tap "Register Lot & Receive Vials."

Tech users: If the reagent already exists in LabAid, the lot is registered right away. If it's a new reagent, the button reads "Submit Request for Review" and the lot waits for a Supervisor or Admin, who reviews it from the Dashboard's "Pending Reagents" card.

Creating a new reagent during registration:
1. If no matching reagent exists, pick "+ New Reagent" (or "+ Request New Reagent" for Techs) in the Reagent list.
2. Fill in: Designation (RUO/ASR/IVD), Target, Fluorochrome, Clone, Vendor, Catalog Number.
3. Optionally set a stability period (days an opened vial stays usable) and stock thresholds.
4. Submit — the reagent is created (or requested) along with the lot.`,
      },
      {
        id: "move-vials-scan",
        title: "How to Move Vials from the Scan Page",
        body: `When you look up a lot, all storage containers holding its vials appear as grids below the lot details.

1. Find the container you want to move vials from.
2. Tap the "Move" button in that container's header.
3. Move mode activates — the grid shows source and destination panels.
4. Select vials to move by tapping the highlighted cells (vials from this lot are already highlighted).
5. Switch to the destination panel and choose a target container.
6. Tap the empty cells where you want to place the vials.
7. Tap "Move N Vial(s)" to confirm.

This is a quick way to rearrange vials without leaving the Scan page. For bulk moves across containers, the Storage page may be more convenient.`,
      },
    ],
  },
  {
    id: "inventory-storage",
    title: "Reagents & Storage",
    articles: [
      {
        id: "browse-inventory",
        title: "How to Browse and Search Reagents",
        body: `Go to the Reagents page to see all antibodies and their lots.

Browsing:
• Toggle between Card view and List view using the buttons in the top right.
• Each antibody shows its target, fluorochrome, designation, vendor, and catalog number.
• Each card shows its usable sealed vials in large type, with "Reorder at" and the antibody's Low Stock Amount underneath, and an OK, Low or Out tag. Usable means approved or awaiting QC, and not expired or failed.
• Badges appear for Reorder (red), Needs QC (yellow), Expiring (yellow), Expired Lot (red) or Overstocked. Once a reagent has an open order, the red Reorder badge is replaced by where the order stands, such as "Awaiting approval" or "Ordered, arriving Jan 5."

Searching and filtering:
• Type in "Search reagents..." to narrow the list.
• Use the "All Designations" dropdown to filter by RUO, ASR, or IVD.
• Click "Needs reorder" or "Overstocked" to see only those reagents.
• Click "Show inactive reagents" at the bottom to include archived items.
• To search by clone, vendor or catalog number, use the Scan / Search page.

Viewing lots:
• Click any antibody to expand it and see all its lots.
• Each lot shows: lot number, expiration date, QC status, vial counts, and a "Current" or "New" FEFO badge.
• Toggle "Show inactive" within the lot section to see archived or fully depleted lots.`,
      },
      {
        id: "create-antibody",
        title: "How to Add a Reagent",
        role: "supervisor",
        body: `Supervisors and Admins can add reagents from two places. Techs can request one by scanning its first lot (see "How to Register a New Lot").

From the Reagents page:
1. Click "+ New Reagent."
2. Fill in the form:
   • Designation — RUO (Research Use Only), ASR (Analyte Specific Reagent), or IVD (In Vitro Diagnostic)
   • Target — The antigen (e.g., CD4, CD8, CD45)
   • Fluorochrome — The conjugated dye (e.g., FITC, PE, APC). You can also create a new fluorochrome with a color here.
   • Clone — The antibody clone name
   • Vendor — The manufacturer
   • Catalog Number — The vendor's catalog/part number
   • For IVD: Name and Short Code fields appear
   • Stability (days) — How many days an opened vial remains usable (optional)
   • Low Stock Amount — When usable sealed vials drop below this, LabAid flags the reagent for ordering (optional)
   • Min Approved Stock — Alerts you when QC-approved sealed vials drop below this, so you can QC a new lot in time (optional)
   • Order Quantity — How many vials to request when stock runs low (optional)
   • Max Stock — The most vials you want on hand; above this the reagent shows as Overstocked (optional)
3. Click "Create Reagent."

During lot registration:
• When scanning a new barcode that doesn't match an existing antibody, the registration form lets you create one inline. See "How to Register a New Lot" for details.`,
      },
      {
        id: "create-lot",
        title: "How to Create a Lot Manually",
        body: `Besides scanning a barcode, you can create lots directly from the Reagents page.

1. Go to Reagents and click on an antibody to expand it.
2. Click "+ New Lot" above the lot table.
3. Fill in:
   • Lot Number
   • Vendor Barcode (optional)
   • Expiration Date
   • Quantity — Number of sealed vials to receive
   • Storage Unit — Where to place the vials (optional; defaults to temp storage)
4. Click "Create Lot."

The lot is created and the specified number of sealed vials are immediately received into inventory.`,
      },
      {
        id: "count-reagents",
        title: "How to Count Reagent Stock",
        body: `Use a count to check LabAid against what's really on the shelves, for example once a month or before an inspection.

1. Go to Reagents and click "Print count sheet." It lists every lot with sealed vials, grouped by storage location.
2. Count the sealed vials in each location and write the numbers on the sheet.
3. Back in Reagents, click "Enter counts" and type each number in. Rows you leave blank aren't changed.
4. Click "Review and save." LabAid lists every difference between your count and its records.
5. Enter a reason for the differences (for example "Monthly count, 2 vials not found") and click "Save counts."

Vials you didn't find are marked depleted, and extra vials you found are added. Every counted row is recorded in the audit log with your reason.

Read Only users can view and print the count sheet but can't save a count.`,
      },
      {
        id: "qc-approval",
        title: "How to Approve or Fail QC on a Lot",
        role: "supervisor",
        body: `New lots start with a "Pending" QC status. Supervisors and Admins can approve or fail QC.

From the Reagents page:
1. Expand the antibody and find the lot.
2. Click the green "Approve" button on the lot.
3. The lot's QC status changes to "Approved."

To fail QC, open the lot's actions menu (⋯), choose "Fail QC" and enter the reason. Vials from a failed lot can't be opened.

If your lab requires QC documents (the "Require QC document" setting):
1. Click Approve on a lot that has no QC document attached.
2. A prompt appears telling you a QC document is required.
3. Click "Continue" to open the document upload modal.
4. Upload the document, check "This is a lot verification/QC document," and click "Upload & Approve."
5. The document is attached and QC is approved in one step.

From the Scan page:
• After looking up a lot, if it has a QC warning, an inline "Approve" button appears right next to the warning. Tap it to approve instantly.

From the Dashboard:
• The "Pending QC" card shows all lots awaiting approval. Click a lot to go to its antibody on the Reagents page.`,
      },
      {
        id: "upload-documents",
        title: "How to Upload Documents to a Lot",
        role: "supervisor",
        body: `Supervisors and Admins can attach documents (QC certificates, COAs, etc.) to any lot. Everyone in the lab can open them.

1. Go to Reagents and expand the antibody.
2. Open the lot's actions menu (⋯) and choose "Docs."
3. In the document modal, click "Choose File" and select your file.
4. Enter an optional description.
5. Check "This is a lot verification/QC document" if it's a QC-related document.
6. Click "Upload."

Uploaded documents appear in the modal list. Click a document name to download it in a new tab.

QC documents are marked with a special badge and are used to satisfy the "QC Document Required" lab setting.`,
      },
      {
        id: "archive-lots",
        title: "How to Archive a Lot",
        role: "supervisor",
        body: `Archiving hides fully used lots to keep your inventory clean.

1. Go to Reagents and expand the antibody.
2. Find the lot, open its actions menu (⋯) and choose "Archive."
3. If the lot still has sealed vials, a warning appears. You can still proceed.
4. Optionally enter an archive note explaining why.
5. Confirm.

Archived lots are hidden by default. To see them, toggle "Show inactive" in the lot section.

To unarchive a lot, find it with "Show inactive" enabled and choose "Unarchive" from its actions menu.`,
      },
      {
        id: "edit-lot",
        title: "How to Edit Lot Details",
        body: `You can correct a lot's information after creation.

1. Go to Reagents and expand the antibody.
2. Find the lot, open its actions menu (⋯) and choose "Edit."
3. You can change the lot number, vendor barcode, and expiration date.
4. Save your changes.

Once a lot has passed QC, only a Supervisor or Admin can change its lot number or expiration date, and they must give a reason.

All edits are recorded in the audit log.`,
      },
      {
        id: "change-fluoro-color",
        title: "How to Change a Fluorochrome Color",
        body: `Fluorochrome colors are used throughout the app to color-code antibody cards and storage grid cells, making it easier to visually identify reagents at a glance.

From the Fluorochromes page:
1. Go to the Fluorochromes page (under the Admin section in the sidebar).
2. Find the fluorochrome in the table.
3. Click the color swatch in the Color column to open a color picker.
4. Choose the new color. The change is saved immediately and applies everywhere that fluorochrome appears.
5. You can also add new fluorochromes from this page by clicking "+ New Fluorochrome."

From the Reagents page (Card view):
1. Find the antibody card whose fluorochrome color you want to change.
2. Hover over the colored circle in the top-left corner of the card — a small pencil icon appears.
3. Click the circle to open a color picker.
4. Choose the new color. The change is saved immediately.

This updates the color for the fluorochrome itself, so every antibody using the same fluorochrome will reflect the new color.

Note: Only Admins and Supervisors can change fluorochrome colors. The color circle is not editable for Tech or Read Only users.`,
      },
      {
        id: "create-storage",
        title: "How to Create a Storage Unit",
        role: "supervisor",
        body: `Storage units represent physical containers like fridges, freezers, or benchtop holders.

1. Go to the Storage page.
2. Click "+ New Storage Unit."
3. Fill in:
   • Name — A descriptive label (e.g., "Main Fridge Rack A")
   • Rows — Number of rows in the grid (1–26)
   • Columns — Number of columns (1–26)
   • Temperature — Optional label (e.g., "4°C", "-20°C")
4. Click "Create."

The new unit appears as a card on the Storage page. Click it to view its grid.

Temporary Storage: When vials are received without selecting a container, they go to a system-managed temporary storage unit (shown with an "Auto" badge). This unit resizes automatically and can't be deleted.`,
      },
      {
        id: "stock-mode",
        title: "How to Stock Vials into Storage (Stock Mode)",
        body: `Stock mode lets you quickly place vials into a storage grid using barcode scanning.

1. Go to the Storage page and click a storage unit card to load its grid.
2. Click "Stock" in the grid header.
3. A barcode input field appears with a "next slot" indicator showing the first empty cell.
4. Scan a barcode — the system automatically places the lot's vials into the next empty cell.
5. A success message shows the antibody name, lot, and cell location.
6. The indicator advances to the next empty cell, ready for the next scan.
7. Repeat for additional lots/vials.
8. Click "Exit Stocking" when done.

This mode is ideal for quickly shelving a batch of newly received vials.`,
      },
      {
        id: "move-vials-storage",
        title: "How to Move Vials Between Storage (Move Mode)",
        body: `Move mode lets you rearrange vials between containers.

1. Go to the Storage page and click a storage unit card.
2. Click "Move" in the grid header.
3. A lot selector dropdown appears listing all lots stored in this container with vial counts.
4. Select a lot — all cells containing that lot's vials are automatically selected. You can also manually tap individual cells.
5. Use the arrow toggle to switch to the destination panel.
6. Choose a destination container.
7. Tap the empty cells where you want to place the vials. The number of selected source and destination cells must match.
8. Click "Move N Vial(s)" to confirm.

Use cases:
• Consolidating split lots into one container
• Clearing out a rack before deleting it
• Moving vials from temporary storage to a permanent rack

Tip: The Dashboard's "Temp Storage" section also offers move controls — click a lot to expand the temp storage grid with move mode pre-activated.`,
      },
      {
        id: "delete-storage",
        title: "How to Delete a Storage Unit",
        role: "admin",
        body: `Only Admins can delete storage units, and only if they're empty.

1. Go to the Storage page.
2. Find the storage unit card and click the trash icon.
3. A confirmation prompt appears: "Delete this unit?"
4. Click "Yes, delete."

The unit is soft-deleted (deactivated) and no longer appears on the Storage page.

If the unit still has vials in it, the delete will be rejected. Move all vials out first using Move mode. Temporary storage units cannot be deleted.`,
      },
    ],
  },
  {
    id: "supplies",
    title: "Lab Supplies",
    articles: [
      {
        id: "add-supply",
        title: "How to Add a Supply",
        role: "supervisor",
        body: `Supplies are everything that isn't a reagent: gloves, pipette tips, tubes, buffers.

1. Go to Supplies and click "+ New Supply."
2. Enter the name, and optionally a category, vendor, catalog number and location.
3. Set "Counted by the" to the unit techs take off the shelf (for example box).
4. If you buy it in bigger packs, fill in "Ordered by the" (for example case) and how many units come in one. Receiving and ordering can then be entered in cases.
5. Set "Reorder at" to the stock level that should trigger an order, and optionally an order quantity in packs.
6. Turn on "Track lot and expiry" only for items with an expiration date, such as buffers.

Click Edit on a supply's details to change any of this later.

To set up or change many supplies at once, click "Import from spreadsheet." Download the sheet (your current supplies, or two examples), edit it in Excel or Google Sheets, save it as CSV and upload it. LabAid shows what each row will do and saves nothing until every row is valid. Rows with the same name as an existing supply update it, blank cells leave fields unchanged, and "In stock now" records a count.`,
      },
      {
        id: "use-receive-supply",
        title: "How to Use and Receive Supplies",
        body: `Each supply card shows how many units are in stock, its reorder level, and OK, Low or Out.

• Use 1 takes one unit off the shelf. Open the card and click Use to take more.
• Receive adds stock. Enter cases or boxes; for a supply that tracks expiry, also enter the lot and expiration date.
• If the supply has an order on its way, Receive records the delivery against that order, so the order closes when everything has arrived.

To count the shelves, click "Print count sheet", count, then click "Enter counts" and type what you found.`,
      },
      {
        id: "order-supply",
        title: "How to Order Supplies",
        body: `When a supply drops below its reorder level after a use, discard or count, LabAid adds it to the Orders page as needing to be ordered, just like a low antibody. Nothing is sent to a vendor.

To order one yourself, click Order on a low supply (or in its details), or go to Orders, click "+ New Order" and choose "Lab supply." Quantities are in the packs you buy, so 2 cases of 10 boxes adds 20 boxes to stock when received.`,
      },
    ],
  },
  {
    id: "ordering",
    title: "Ordering Reagents",
    articles: [
      {
        id: "request-order",
        title: "How to Request a Reagent Order",
        body: `Most of the time you don't need to start one. When an antibody's sealed vials drop below its Low Stock Amount, LabAid adds an order request for it on the Orders page and emails supervisors and lab admins. The request asks for the antibody's Order Quantity (or the Low Stock Amount if that's blank), and its note says how low stock was. Nothing is sent to a vendor. Supervisors can change the quantity before approving. Lab admins can turn this off in Settings ("Flag low stock for ordering").

You can also start an order yourself, in two ways.

From the Dashboard:
1. Open the Low Stock list.
2. Click "Reorder" next to the antibody. The vendor, catalog number and quantity (its Order Quantity, or enough to reach the reorder point) are filled in for you.
3. Adjust the quantity if needed. If you've placed it with the vendor, add the PO and expected date and click "Save Order"; otherwise choose "Not yet" and click "Request Order."

From the Orders page:
1. Click "+ New Order."
2. Choose a reagent. For one your lab doesn't stock yet, click "+ New reagent" and fill in its details: it's added to inventory along with the order, with its own low-stock settings, so it can be scanned and received like any other.
3. Enter the quantity, and optionally the unit price, cost center and a note.
4. If you already placed the order with the vendor, choose "Yes, I placed it" and add the PO number and expected delivery date, then click "Save Order." Otherwise choose "Not yet" and click "Request Order."

Supervisors and lab admins can record an order as placed right away. Techs can too when the lab doesn't require approval; otherwise a tech's order waits for a supervisor or lab admin.

Once an antibody has an open order, the Dashboard and Reagents page show where it stands instead of asking you to reorder it again:
• Awaiting approval: a tech asked for it and a supervisor or lab admin still has to approve it. Nothing has been bought yet. (In labs that don't require approval this reads "Not ordered yet".)
• Approved, not ordered yet: approved, but nobody has placed it with the vendor yet.
• Ordered: placed with the vendor and on its way, with the expected arrival date when one was entered.
• Backordered: the vendor is out of stock and will ship it later.
Hover over a status to see what it means.`,
      },
      {
        id: "approve-place-order",
        title: "How to Approve and Place Orders",
        role: "supervisor",
        body: `The Orders link in the sidebar shows a count of requests waiting for approval.

1. Go to the Orders page. The Open tab lists every order that isn't finished.
2. For a new request, click "Approve" or "Reject." Rejecting asks for a short reason, which the requester can see. If you're placing it yourself, skip "Approve" and click "Mark ordered": that approves and records it in one step.
3. "Mark ordered" takes the PO number, the vendor's order number and the expected delivery date. You can also click it from the low-stock list on the Dashboard.
4. If the vendor reports a delay, click "Backordered" and enter the new expected date. Click "Back in stock" when the vendor ships it.`,
      },
      {
        id: "receive-order",
        title: "How to Receive an Order",
        body: `Everyone can see what the lab is waiting on: the Dashboard's "Incoming Orders" card and the Scan / Search page list every order placed with a vendor, soonest first, with overdue ones flagged in red. Scanning a vial of a reagent that's on order shows "The lab is expecting this reagent" with how many vials are still expected.

When the box arrives, click "Receive" on the order (on the Dashboard, Scan / Search or the Orders page), or "Receive against this order" after scanning a vial. Enter the lot number and expiration date from the vial (or tap a lot you've received before), how many vials arrived, and where they're stored. Click "Receive into inventory": the vials are added to inventory and counted toward the order in one step.

You can also receive the usual way on the Scan / Search page (see "How to Receive Vials into Inventory"). Afterwards, LabAid checks for an open order for that antibody. If there is exactly one, the vials are counted toward it right away and a banner confirms it. If they weren't for that order, click "Undo" on the banner. If the antibody has more than one open order, the banner asks which one the vials are for.

Partial deliveries are fine. The order shows "2 of 5 received" and stays open until everything has arrived.

To keep the paperwork with the order, attach the packing slip in the receive dialog (a phone photo works), or click "Documents" on any order, open or finished, to upload invoices, certificates of analysis, quotes and other files. Everyone in the lab can open them; the person who uploaded a file or a supervisor can delete it.`,
      },
    ],
  },
  {
    id: "cocktails",
    title: "Cocktails",
    articles: [
      {
        id: "cocktail-overview",
        title: "What Are Cocktails?",
        body: `In flow cytometry, a cocktail is a combination of fluorochrome-conjugated antibodies that your lab mixes together into a single tube for staining. Instead of pipetting each antibody individually per sample, technicians prepare a cocktail batch in advance and use it to stain multiple markers in one step — reducing pipetting errors, improving consistency between runs, and saving time.

Key concepts:
• Cocktail — A saved definition listing which antibodies (and volumes) make up the mix. Cocktails are reusable templates.
• Cocktail Lot — A physical batch prepared from a cocktail definition. Each lot tracks its preparation date, expiration date, source antibody lots, QC status, and renewal history.
• Shelf Life — How many days a prepared cocktail lot stays usable, set per cocktail.
• Renewals — Some cocktail lots can be renewed (re-validated) to extend their usable life. The cocktail definition controls how many renewals are allowed.

The Cocktails page is only visible when the "Cocktails" setting is enabled by a Lab Admin. Go to Settings to turn it on.`,
      },
      {
        id: "create-cocktail-recipe",
        title: "How to Create a Cocktail",
        role: "supervisor",
        body: `A cocktail definition specifies which antibodies go into the mix and in what amounts.

1. Go to the Cocktails page.
2. Click "+ New."
3. Fill in:
   • Recipe Name — A descriptive name (e.g., "T-Cell Panel" or "B-Cell Cocktail")
   • Shelf Life (days) — How long a prepared lot is usable
   • Max Renewals — How many times a lot can be renewed (leave blank for unlimited)
4. Add components:
   • Select an antibody from your inventory for each component
   • Optionally enter a volume in microliters
   • Use "+ Component" to add more rows
   • You can also type a free-text name for non-antibody components (e.g., "Brilliant Stain Buffer")
5. Click "Create."

The cocktail appears as a card on the Cocktails page. Click it to see its lots and details.`,
      },
      {
        id: "edit-cocktail-recipe",
        title: "How to Edit a Cocktail",
        role: "supervisor",
        body: `You can update a cocktail's name, shelf life, renewal limit, and components at any time.

1. Go to the Cocktails page and click the cocktail card to expand it.
2. Click "Edit Cocktail" inside the expanded section.
3. Make your changes — add, remove, or reorder components as needed.
4. Click "Save."

Editing a cocktail definition does not affect lots that have already been prepared — they retain their original composition.`,
      },
      {
        id: "prepare-cocktail-lot",
        title: "How to Prepare a Cocktail Lot",
        body: `Preparing a lot records that you physically mixed a batch of the cocktail.

1. Go to the Cocktails page and click the cocktail card to expand it.
2. Click "Prepare Lot" inside the expanded section.
3. Fill in:
   • Lot Number — A unique identifier for this batch
   • Preparation Date — When you mixed it (defaults to today)
   • Expiration Date — Auto-calculated from shelf life, but you can adjust it
   • Number of Tests — How many tests this batch provides (optional)
4. For each component, select which source lot from your inventory was used. This creates full traceability from the cocktail back to individual reagent lots.
5. Click "Prepare Lot."

The new lot appears under the cocktail card with a "Pending" QC status.`,
      },
      {
        id: "cocktail-qc",
        title: "How to Approve QC on a Cocktail Lot",
        role: "supervisor",
        body: `Newly prepared cocktail lots start with a "Pending" QC status. A Supervisor or Admin must approve them before they're considered validated.

1. Go to the Cocktails page and expand the cocktail.
2. Click the lot row to expand its details.
3. Click "Approve QC." A confirmation dialog appears.
4. Click "Approve" to confirm. The lot's status changes to "Approved."

You can also attach QC documents to a cocktail lot by clicking the "Documents" button on the expanded lot.`,
      },
      {
        id: "renew-cocktail-lot",
        title: "How to Renew a Cocktail Lot",
        role: "supervisor",
        body: `Renewing extends a cocktail lot's expiration date by another shelf-life period. This is used when the cocktail has been re-validated and is still good.

1. Find the approved lot on the Cocktails page and click it to expand.
2. Click the "Renew" button.
3. The expiration date advances by the cocktail's shelf life, and the renewal count increases.

Renewal is only available when:
• The lot has been QC approved
• The lot is still active (not depleted or archived)
• The lot hasn't exceeded the cocktail's maximum renewal limit`,
      },
      {
        id: "deplete-archive-cocktail",
        title: "How to Deplete or Archive a Cocktail Lot",
        body: `Deplete: Marks a lot as fully used up.
1. Find the lot on the Cocktails page and click it to expand.
2. Click the "Deplete" button.
3. The lot status changes to "Depleted."

Archive: Hides a lot from the default view to keep things tidy.
1. Click the lot to expand it and click the "Archive" button.
2. Optionally enter an archive note.
3. Confirm.

To see archived lots, toggle "Show inactive" at the bottom of the cocktail's lot list.`,
      },
      {
        id: "cocktail-documents",
        title: "How to Upload Documents to a Cocktail Lot",
        role: "supervisor",
        body: `Supervisors and Admins can attach documents (validation reports, COAs, etc.) to any cocktail lot.

1. Find the lot on the Cocktails page and click it to expand.
2. Click the "Documents" button.
3. In the modal, click "Choose File" and select your document.
4. Enter an optional description.
5. Click "Upload."

Uploaded documents appear in the modal list. Click a document name to download it. Lots with QC documents show "Documents (QC)" on the button.`,
      },
    ],
  },
  {
    id: "admin-settings",
    title: "Administration",
    articles: [
      {
        id: "create-user",
        title: "How to Create a User Account",
        role: "admin",
        body: `Only Lab Admins can create new user accounts.

1. Go to the Users page.
2. Click "+ New User."
3. Fill in:
   • Full Name
   • Email address
   • Role — Choose from Lab Admin, Supervisor, Tech, or Read Only
4. Click "Create User."
5. An invitation email is sent to the user with a link to set their password.

Best practices:
• Give each person their own account for accurate audit trails.
• Use "Tech" for most lab staff.
• Use "Supervisor" for senior staff who need to approve QC and lot requests.
• Use "Read Only" for compliance officers or auditors.`,
      },
      {
        id: "reset-password",
        title: "How to Reset or Change a Password",
        body: `There are several ways to reset or change a password depending on your situation.

If you want to change your own password (while logged in):
1. Click the "More options" button (...) at the bottom of the sidebar.
2. Click "Change Password."
3. Enter your current password, then choose a new one.
4. Your new password must be at least 10 characters with an uppercase letter, a lowercase letter, and a number. Validation indicators appear below the field as you type.
5. Re-enter the new password in the "Confirm Password" field.
6. Click "Update Password."

If you forgot your password:
1. On the login screen, click "Forgot password?"
2. Enter your email address.
3. Check your inbox for a password reset link and follow the instructions.

If your lab uses SSO (Single Sign-On):
Your password is managed by your organization's identity provider (e.g., Microsoft Entra, Google Workspace). Follow your company's policy for resetting your SSO credentials — LabAid cannot reset these passwords.

If you're a Lab Admin resetting another user's password:
1. Go to the Users page.
2. Find the user and click "Reset Password" in the actions column.
3. A reset email is sent to the user with a link to set a new password.`,
      },
      {
        id: "lab-settings",
        title: "How to Configure Lab Settings",
        role: "admin",
        body: `Lab settings control how your entire lab operates. Only Lab Admins can change them.

1. Go to the Settings page (under Admin in the sidebar).

Available settings:

Lab name
Click "Rename" to change the name shown in the sidebar, reports and emails.

Sealed counts only
When ON, the dashboard and inventory skip opened/depleted vial tracking and only count sealed inventory. Useful for labs that only track unopened stock.

QC document required
When ON, a QC document must be uploaded to a lot before its QC status can be approved. This enforces documentation compliance.

Order approval
When ON, reagent orders requested by techs wait for a supervisor or lab admin to approve them. When OFF, every order is approved as soon as it is requested.

Flag low stock for ordering
When ON (the default), an antibody that drops below its Low Stock Amount gets an order request on the Orders page, and supervisors and lab admins get an email. It is never sent to a vendor. When OFF, low stock only shows as the red "Reorder" badge.

Expiry warning
Set the number of days before expiration to flag lots as expiring soon. Lots within this window appear in the "Expiring Lots" section on the Dashboard. Accepts values from 1 to 365.

Daily alert email
Each morning, Supervisors and Admins get one email listing lots that just entered the expiry warning window or are waiting for QC.

Monthly spend email
At the start of each month, Lab Admins get an email with what the lab spent on orders the month before, by vendor and category.

Storage tracking
When ON, the Storage page is visible and storage-related options appear in scan workflows. When OFF, all storage features are hidden. Useful for labs that don't track physical vial locations.

Supplies
When ON (the default), the Supplies page is visible for gloves, tips, buffers and other stock that isn't a reagent.

Cocktail tracking
When ON, the Cocktails page is visible and cocktail recipe management is enabled. When OFF, all cocktail features are hidden.

Single Sign-On (SSO)
SSO is available on enterprise plans. If enabled for your lab, a "Configure" button appears to set up Microsoft Entra ID or Google Workspace.

Export all lab data
Downloads one zip with every record as spreadsheets (reagents, lots, vials, supplies, orders, audit trail) and every uploaded document.

Sites
Click "Add a site" to open another location with its own staff, inventory and QC, billed together with your lab.

The "Support access" toggle is located on the Support page, not on Settings. See "How to Enable Support Access" for details.

At the bottom of the Settings page, a "Run setup wizard" link lets you re-run the initial lab configuration wizard.`,
      },
      {
        id: "enable-support",
        title: "How to Enable Support Access",
        role: "admin",
        body: `The support access toggle controls whether LabAid staff can view your lab's data to help troubleshoot issues.

How to turn it on:
1. Go to the Support page (under Admin in the sidebar).
2. Toggle "Support access" to ON at the top of the page.

How to turn it off:
• Toggle the same setting to OFF at any time.

What happens when it's ON:
• LabAid support staff can view your inventory, lots, storage, audit log, and other lab data.
• They can perform actions to help resolve issues (correcting data, demonstrating features, etc.).
• Every action they take is clearly marked as a "Support Action" in your audit log, so you always know what was done.

What happens when it's OFF:
• Support staff cannot access your lab at all. Your data remains completely private.

When to use it:
• Turn it ON when you've submitted a support ticket and need hands-on help, or when you want LabAid staff to assist with setup.
• Turn it OFF when you no longer need assistance. This is a good security practice.

Privacy: Support access is OFF by default when your lab is created. Only a Lab Admin can enable it.`,
      },
      {
        id: "review-lot-requests",
        title: "How to Review Lot Requests",
        role: "supervisor",
        body: `When Tech users register a lot for a reagent that doesn't exist in LabAid yet, it's submitted as a request for review.

1. Go to the Dashboard. The "Pending Reagents" card shows how many requests are waiting (the Dashboard link in the sidebar shows the count too).
2. Click the card to expand the list.
3. Each request shows: the proposed reagent name, who submitted it, lot number, quantity, and submission date.
4. Click "Review" on a request to open the review modal.
5. You can see all the proposed details — reagent info, lot number, expiration, quantity, storage choice, and any notes.
6. Choose:
   • Approve — The reagent and lot are created, and vials are received into inventory.
   • Reject — Enter a rejection note explaining why, and the request is declined.

Approved requests appear in the audit log as a lot creation. Rejected requests notify the submitter.`,
      },
      {
        id: "audit-log",
        title: "How to Use the Audit Log",
        body: `The Audit Log records every action taken in your lab — receiving, opening, depleting, moving, QC changes, user management, and more.

Browsing:
• Go to the Audit Log page. Recent entries are shown with timestamp, user, action, entity, and any notes.
• Actions are color-coded by type (e.g., green for receives, red for depletes).
• Entries from LabAid support staff are tagged with a "Support" badge.

Filtering:
• Antibody / Cocktail dropdown — Show only entries related to a specific antibody or cocktail recipe.
• Lot dropdown — (appears after selecting an antibody) Filter to a specific lot.
• Actions dropdown — Multi-select specific action types like "Received," "Opened," "QC Approved," "User Created," etc. Actions are grouped by category (Vials, Lots, Antibodies, Cocktails, Other, Support).
• Date range picker — Click to open a month calendar. Click a month to select it, or Shift+click to select a range. Click a year to select the entire year. Click "Clear" to reset.

If your selected date range misses events, a helpful banner appears suggesting a wider range. Click "Include months" to auto-adjust.

Active filters show as removable chips above the table. Click the X on any chip to remove it, or "Clear all" to reset everything.

Quick scope buttons:
• Within the table, each entry has small "lot" or "ab" buttons that let you instantly filter the entire log to that entity.

Exporting:
• Click "Export CSV" to download all currently visible entries as a spreadsheet-compatible CSV file. Useful for compliance reporting.

The log loads 100 entries at a time. Click "Load more" at the bottom to see older entries.`,
      },
      {
        id: "reports",
        title: "How to Generate Compliance Reports",
        body: `The Reports page lets you generate and export compliance-ready reports in CSV or PDF format.

1. Go to the Reports page (under Review in the sidebar).
2. Click a report card to expand it and see filter options.
3. Optionally filter by antibody, lot, cocktail recipe, or date range depending on the report type.
4. Click "CSV" or "PDF" to download the report.

Available reports:

On-Hand Reagents — Every lot with vials left right now: expiration date, days left, QC status, whether it counts as usable stock, and where the sealed vials are stored. Filter by reagent.
Lot Activity — Per-lot milestones: received date, QC approval, opened dates. Filter by reagent, lot, and date range.

Usage by Lot — Consumption analytics per lot: vials received vs consumed, average usage rate per week, and lot status.

Usage by Month — Monthly consumption trend: vials opened, active lots, and average usage rate per week for each month.

Spend — (Supervisors and Admins) What the lab spent on placed orders, by month, vendor and category.

Orders — Every order, reagents and supplies, with who requested and placed it, PO and vendor order numbers, cost, expected and delivered dates, days to deliver, lots received and how many documents are attached. Filter by reagent, vendor, status (or all open orders) and requested date.

Cocktail Lots — Cocktail lot traceability: recipe, source lots, preparation and expiration dates, QC status, and renewals. Filter by cocktail recipe.

Admin Activity — (Admins only) User management, settings changes, support sessions, and other administrative actions.

Audit Trail Export — Full audit log with user, action, entity, and timestamps. Filterable by date range, entity type, and action.

Every other report is available to everyone in the lab, including Read Only users.`,
      },
      {
        id: "billing",
        title: "How to Manage Billing and Subscriptions",
        role: "admin",
        body: `The Billing page lets Lab Admins view and manage the lab's subscription. It is not shown for demo labs.

To open Billing, click "Billing" (or "Subscribe" if you're on a trial or cancelled) in the Admin section of the sidebar.

What you'll see depends on your subscription status:

Trial:
A pricing card shows the plan details, included features, and a "Subscribe Now" button. A message shows how many days remain in your free trial. Click "Subscribe Now" to choose a payment method (card or invoice).

Active subscription:
The page shows your plan name and status badge, price, a "Manage Billing" button (opens the Stripe customer portal), renewal date, and detail cards for Current Period, Next Payment, Payment Method, Billing Email, and Customer Since. A "What's included" section lists all plan features.

Enterprise plans show single sign-on (Microsoft Entra ID or Google Workspace), done-for-you setup, priority support, and help with purchasing paperwork. Standard plans can upgrade to Enterprise using the "Upgrade to Enterprise" button that appears at the bottom.

If you pay monthly, a "Switch to yearly" button shows how much you'd save. If you pay yearly by card, a "Switch to invoice" link appears next to the payment method.

Extra sites added from Settings are billed on the same subscription and listed under "Extra Sites."

Past Due:
A warning banner explains that your payment is past due. The main button changes to "Update Payment" so you can fix the payment method via the Stripe portal.

Cancelled:
A message explains the cancellation reason. A "Reactivate Subscription" button lets you re-subscribe.

Non-admin users cannot see or access the Billing page. If your subscription lapses, a banner appears at the top of every page for all users indicating the account status, with an action button visible only to Admins.`,
      },
      {
        id: "submit-ticket",
        title: "How to Get Help from LabAid Support",
        body: `You can reach the LabAid team two ways: a support ticket from inside the app, or an email to support@labaid.io. Anyone in the lab can email. Tickets are opened by Supervisors and Admins, so Techs and Read Only users can email or ask their Supervisor to open one.

To open a ticket:
1. Go to Support and switch to the "Tickets" tab.
2. Click "+ New Ticket."
3. Enter a subject line summarizing your issue.
4. Describe the problem in detail. Include specifics like lot numbers, reagent names, what you clicked, and any error message.
5. Click "Submit Ticket."

Your ticket appears in the list with an "Open" status badge. Every Supervisor and Admin in your lab can see it and reply.

When LabAid replies:
• The person who opened the ticket gets an email, and the reply appears on the ticket.
• Click the ticket to read the conversation, type in the box at the bottom and click "Reply."
• If a ticket was resolved but the problem is back, just reply. The ticket reopens.

Status badges tell you where things stand:
• Open — Waiting for LabAid
• In Progress — LabAid is working on it
• Resolved — LabAid has answered or fixed it
• Closed — Finished

Tip: If the support team needs to look at your lab's data, a Lab Admin can turn on Support Access (see "How to Enable Support Access").`,
      },
    ],
  },
];
