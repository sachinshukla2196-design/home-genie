"""HOME GENIES demo catalogue (founder work order 2026-12-10, Part 9): 23 ILLUSTRATIVE products for the isolated demo only.

- Names, prices and stock are illustrative demo values, not approved listings or commercial prices. `mrp` is the illustrative
  compare-at price; it is shown struck through only because the demo needs to show how a discount looks.
- Sub-categories are the existing catalogue template choices (backend/catalogue_templates.py), so filters and the product form
  behave exactly as they do for live products.
- Images are the original illustrations in frontend/public/demo/products/<slug>.webp (sources: frontend/demo-assets/products/*.svg,
  drawn for this project; no third-party asset, no hotlink). Replace them with real photography before any live listing.
- No medical, therapeutic or guaranteed-result claim is made for any beauty product.
- GST uses the product form's default rate (5 %): tax rates for real listings come from the vendor and the tax adviser.
"""

SUPPLIER_NOTE = "Illustrative demo product. Not a live listing; no real supplier is implied."

# (slug, sku, name, category, subcategory, selling_price, mrp, stock, keywords, description, highlights, variants)
PRODUCTS = [
    # ---------------------------------------------------------------- Sarees
    ("everyday-cotton-saree", "DEMO-SAR-001", "Everyday Cotton Saree", "Sarees", "Cotton", 899, 1199, 40,
     ["cotton saree", "daily wear", "saree"], "A soft cotton saree for daily wear, with a simple woven border. 5.5 m with blouse piece.",
     ["Soft cotton", "Easy to drape", "Blouse piece included"], []),
    ("printed-daily-wear-saree", "DEMO-SAR-002", "Printed Daily Wear Saree", "Sarees", "Printed", 749, 999, 35,
     ["printed saree", "daily wear"], "A lightweight printed saree in an all-over floral pattern for everyday use.",
     ["Lightweight", "All-over print"], [{"sku": "DEMO-SAR-002-BLU", "attributes": {"colour": "Blue"}, "stock": 18},
                                          {"sku": "DEMO-SAR-002-GRN", "attributes": {"colour": "Green"}, "stock": 17}]),
    ("soft-silk-festive-saree", "DEMO-SAR-003", "Soft Silk Festive Saree", "Sarees", "Silk", 2799, 3499, 20,
     ["silk saree", "festive", "occasion"], "A soft silk-finish saree with a contrast zari-style border for festive occasions.",
     ["Silk finish", "Contrast border", "Festive wear"], []),
    ("elegant-party-wear-saree", "DEMO-SAR-004", "Elegant Party Wear Saree", "Sarees", "Embroidered", 2199, 2899, 15,
     ["party wear saree", "embroidered"], "A party wear saree with light embroidery along the border and pallu.",
     ["Light embroidery", "Party wear"], []),
    ("traditional-handloom-saree", "DEMO-SAR-005", "Traditional Handloom-Style Saree", "Sarees", "Handloom", 1899, 2399, 18,
     ["handloom style", "traditional saree"], "A traditional handloom-style saree with a checked body and temple-style border.",
     ["Handloom-style weave", "Temple-style border"], []),
    # ---------------------------------------------------------------- Fashion
    ("everyday-printed-kurti", "DEMO-FAS-001", "Everyday Printed Kurti", "Fashion Products", "Kurtas & sets", 649, 899, 50,
     ["kurti", "printed kurti", "daily wear"], "A straight-cut printed cotton kurti for daily wear.",
     ["Straight cut", "Cotton blend"], [{"sku": "DEMO-FAS-001-M", "attributes": {"size": "M"}, "stock": 20},
                                        {"sku": "DEMO-FAS-001-L", "attributes": {"size": "L"}, "stock": 18},
                                        {"sku": "DEMO-FAS-001-XL", "attributes": {"size": "XL"}, "stock": 12}]),
    ("festive-anarkali-kurti", "DEMO-FAS-002", "Festive Anarkali Kurti", "Fashion Products", "Ethnic wear", 1499, 1999, 24,
     ["anarkali", "festive kurti", "ethnic wear"], "A flared Anarkali kurti with a printed yoke for festive occasions.",
     ["Flared Anarkali cut", "Printed yoke"], []),
    ("everyday-handbag", "DEMO-FAS-003", "Women's Everyday Handbag", "Fashion Products", "Bags", 1199, 1599, 30,
     ["handbag", "bag", "women"], "A roomy everyday handbag with two handles and an inner zip pocket.",
     ["Two handles", "Inner zip pocket"], []),
    ("fashion-earrings", "DEMO-FAS-004", "Elegant Fashion Earrings", "Fashion Products", "Jewellery", 399, 599, 60,
     ["earrings", "fashion jewellery"], "A pair of lightweight drop earrings in a gold-tone finish. Fashion jewellery.",
     ["Lightweight", "Gold-tone finish"], []),
    ("comfort-footwear", "DEMO-FAS-005", "Daily Wear Comfortable Footwear", "Fashion Products", "Footwear", 799, 1099, 36,
     ["footwear", "sandals", "daily wear"], "Flat sandals with a cushioned footbed for everyday walking.",
     ["Cushioned footbed", "Flat sole"], [{"sku": "DEMO-FAS-005-6", "attributes": {"size": "6"}, "stock": 12},
                                          {"sku": "DEMO-FAS-005-7", "attributes": {"size": "7"}, "stock": 12},
                                          {"sku": "DEMO-FAS-005-8", "attributes": {"size": "8"}, "stock": 12}]),
    ("fashion-combo-set", "DEMO-FAS-006", "Women's Fashion Combo Set", "Fashion Products", "Accessories", 999, 1399, 25,
     ["combo", "accessories", "gift set"], "A combo of a stole, a clutch and a pair of earrings in matching colours.",
     ["Three pieces", "Matching colours"], []),
    # ---------------------------------------------------------------- Beauty (no medical or guaranteed-result claims)
    ("gentle-face-cleanser", "DEMO-BEA-001", "Gentle Daily Face Cleanser", "Makeup, Beauty & Skincare", "Skincare", 299, 399, 80,
     ["face wash", "cleanser", "skincare"], "A gentle foaming face cleanser for daily use. 100 ml.",
     ["Daily use", "100 ml"], []),
    ("hydrating-moisturizer", "DEMO-BEA-002", "Hydrating Face Moisturizer", "Makeup, Beauty & Skincare", "Skincare", 349, 449, 70,
     ["moisturiser", "moisturizer", "skincare"], "A light, non-sticky face moisturiser for everyday use. 50 g.",
     ["Light texture", "50 g"], []),
    ("everyday-sunscreen", "DEMO-BEA-003", "Everyday Sunscreen", "Makeup, Beauty & Skincare", "Skincare", 399, 499, 65,
     ["sunscreen", "skincare"], "A lightweight everyday sunscreen lotion. 50 ml. Follow the directions on the pack.",
     ["Lightweight lotion", "50 ml"], []),
    ("nourishing-hair-oil", "DEMO-BEA-004", "Nourishing Hair Oil", "Makeup, Beauty & Skincare", "Haircare", 249, 329, 90,
     ["hair oil", "haircare"], "A non-sticky hair oil for regular use. 200 ml.",
     ["Non-sticky", "200 ml"], []),
    ("shampoo-conditioner-combo", "DEMO-BEA-005", "Shampoo & Conditioner Combo", "Makeup, Beauty & Skincare", "Haircare", 499, 649, 55,
     ["shampoo", "conditioner", "combo"], "A shampoo and conditioner pair for everyday hair care. 2 x 200 ml.",
     ["Two bottles", "2 x 200 ml"], []),
    ("makeup-essentials-kit", "DEMO-BEA-006", "Everyday Makeup Essentials Kit", "Makeup, Beauty & Skincare", "Makeup", 899, 1199, 30,
     ["makeup kit", "lipstick", "kajal"], "A starter kit with a lipstick, a kajal, a compact and a small brush in a pouch.",
     ["Four items", "Travel pouch"], [{"sku": "DEMO-BEA-006-ROSE", "attributes": {"shade": "Rose"}, "stock": 15},
                                      {"sku": "DEMO-BEA-006-NUDE", "attributes": {"shade": "Nude"}, "stock": 15}]),
    # ---------------------------------------------------------------- Household
    ("kitchen-storage-set", "DEMO-HOU-001", "Kitchen Storage Container Set", "Household Essentials", "Kitchen & dining", 699, 999, 45,
     ["storage containers", "kitchen", "jars"], "A set of six stackable airtight containers in three sizes for the kitchen.",
     ["Six containers", "Airtight lids", "Stackable"], []),
    ("storage-organizer", "DEMO-HOU-002", "Multipurpose Storage Organizer", "Household Essentials", "Storage", 899, 1199, 30,
     ["organiser", "organizer", "storage"], "A foldable fabric organiser with four compartments for clothes, toys or books.",
     ["Foldable", "Four compartments"], []),
    ("steel-kitchen-utility-set", "DEMO-HOU-003", "Stainless Steel Kitchen Utility Set", "Household Essentials", "Kitchen & dining", 1099, 1499, 28,
     ["steel", "kitchen tools", "ladle"], "A five-piece stainless steel set: ladle, spatula, skimmer, serving spoon and stand.",
     ["Five pieces", "Stainless steel", "With stand"], []),
    ("home-cleaning-kit", "DEMO-HOU-004", "Home Cleaning Essentials Kit", "Household Essentials", "Cleaning", 599, 799, 50,
     ["cleaning", "mop", "microfibre"], "A cleaning kit with a spray bottle, two microfibre cloths, a scrub brush and a bucket.",
     ["Five items", "Microfibre cloths"], []),
    ("decorative-table-lamp", "DEMO-HOU-005", "Decorative Table Lamp", "Household Essentials", "Home decor", 1299, 1799, 20,
     ["lamp", "table lamp", "decor"], "A table lamp with a fabric shade and a ceramic-look base. Bulb not included.",
     ["Fabric shade", "Bulb not included"], []),
    ("electric-kettle", "DEMO-HOU-006", "Multipurpose Electric Kettle", "Household Essentials", "Appliances (small)", 1199, 1599, 25,
     ["kettle", "appliance", "small appliance"], "A 1.5 litre electric kettle with automatic switch-off. Follow the instructions in the box.",
     ["1.5 litre", "Automatic switch-off"], []),
]


def product_body(row) -> dict:
    slug, sku, name, cat, sub, price, mrp, stock, keywords, desc, highlights, variants = row
    img = f"/demo/products/{slug}.webp"
    return {"sku": sku, "name": name, "category": cat, "subcategory": sub, "selling_price": price, "mrp": mrp, "stock": stock,
            "description": f"{desc} {SUPPLIER_NOTE}", "short_description": desc[:200], "keywords": keywords[:10],
            "highlights": highlights, "images": [img], "image_alt": {img: f"Illustration of {name.lower()} (demo image)"},
            "brand": "HOME GENIES Demo", "variants": variants, "returnable": True}


# Reward items for the demo (Part 6). "planned" items show how a planned reward looks and can never be redeemed; their points
# figures are DEMO VALUES, not decided prices (no reward catalogue or points price has been approved). The one "available" item
# is a demo-only reward with a small points price so the request -> approve -> hand-over flow can be tried in the demo database.
REWARDS = [
    {"name": "Mixer grinder (demo placeholder)", "name_hi": "मिक्सर ग्राइंडर (डेमो प्लेसहोल्डर)", "status": "planned", "points_required": 15000,
     "stock": 0, "category": "Home appliances", "image": "/demo/products/kitchen-storage-set.webp", "image_alt": "Illustration (demo image)",
     "description": "Demo placeholder showing how a planned reward looks. The points figure is a demo value, not a decided price.",
     "fulfilment_note": "Planned (demo placeholder). No reward, points price or hand-over process has been decided."},
    {"name": "Smart TV (demo placeholder)", "name_hi": "स्मार्ट टीवी (डेमो प्लेसहोल्डर)", "status": "planned", "points_required": 60000,
     "stock": 0, "category": "Home appliances", "image": "", "image_alt": "",
     "description": "Demo placeholder showing how a planned reward looks. The points figure is a demo value, not a decided price.",
     "fulfilment_note": "Planned (demo placeholder). No reward, points price or hand-over process has been decided."},
    {"name": "Demo reward: steel kitchen set (demo only)", "name_hi": "डेमो रिवॉर्ड: स्टील किचन सेट (केवल डेमो)", "status": "available",
     "points_required": 100, "stock": 5, "category": "Kitchen", "image": "/demo/products/steel-kitchen-utility-set.webp",
     "image_alt": "Illustration of a steel kitchen utility set (demo image)",
     "description": "A demo-only reward so the request, approval and hand-over steps can be tried in the demo.",
     "fulfilment_note": "Demo only: nothing is delivered. In the demo, an admin approves and a second admin marks it handed over."},
]
