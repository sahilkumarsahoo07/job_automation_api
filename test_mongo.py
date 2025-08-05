from pymongo import MongoClient

try:
    client = MongoClient(
        "mongodb+srv://ssahoo:oZaJBts4kZBrWW4U@cluster0.7myzfeh.mongodb.net/?retryWrites=true&w=majority&tls=true&tlsAllowInvalidCertificates=true"
    )
    db = client.test
    print("✅ MongoDB connection successful!")
except Exception as e:
    print("❌ Connection failed:", e)
