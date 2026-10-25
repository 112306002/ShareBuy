import boto3
import os
import uuid
from django.conf import settings

def get_r2_client():
    return boto3.client(
        's3',
        endpoint_url=os.getenv('R2_ENDPOINT_URL'),
        aws_access_key_id=os.getenv('R2_ACCESS_KEY_ID'),
        aws_secret_access_key=os.getenv('R2_SECRET_ACCESS_KEY'),
        region_name='auto',
    )

def upload_image_to_r2(file_obj, original_filename):
    """
    上傳圖片到 R2，回傳公開網址
    """
    bucket_name = os.getenv('R2_BUCKET_NAME')
    ext = original_filename.split('.')[-1] if '.' in original_filename else 'jpg'
    key = f"products/{uuid.uuid4()}.{ext}"

    client = get_r2_client()
    client.upload_fileobj(
        file_obj,
        bucket_name,
        key,
        ExtraArgs={'ContentType': file_obj.content_type}
    )

    return public_url_for(key)


def public_url_for(key):
    bucket_name = os.getenv('R2_BUCKET_NAME')
    public_url = os.getenv('R2_PUBLIC_URL')
    if public_url:
        return f"{public_url}/{key}"
    else:
        # 沒有設定自訂網域時，用 R2 的預設公開路徑（需要先在 Cloudflare 開啟 public access）
        account_id = os.getenv('R2_ACCOUNT_ID')
        return f"https://{bucket_name}.{account_id}.r2.dev/{key}"


def upload_public_bytes(data, key, content_type):
    """上傳可以公開瀏覽的檔案（例如商品簡介的型錄 PDF），回傳公開網址。"""
    get_r2_client().put_object(
        Bucket=os.getenv('R2_BUCKET_NAME'),
        Key=key,
        Body=data,
        ContentType=content_type,
    )
    return public_url_for(key)

def _private_bucket_name():
    # 敏感檔案（例如撥款簽名圖）建議放在沒開 public access 的獨立 bucket；
    # 沒設定 R2_PRIVATE_BUCKET_NAME 時退回共用的 R2_BUCKET_NAME。
    return os.getenv('R2_PRIVATE_BUCKET_NAME') or os.getenv('R2_BUCKET_NAME')


def upload_private_bytes(data, key, content_type):
    """
    上傳敏感檔案到 R2，只回傳 object key，不組公開網址；
    讀取一律透過 download_private_bytes 由後端代為取回。
    """
    get_r2_client().put_object(
        Bucket=_private_bucket_name(),
        Key=key,
        Body=data,
        ContentType=content_type,
    )
    return key


def download_private_bytes(key):
    response = get_r2_client().get_object(Bucket=_private_bucket_name(), Key=key)
    return response['Body'].read()


def download_public_bytes(key):
    """從公開 bucket 讀回檔案（例如商品簡介 PDF 給前端 pdf.js 繪製，避免要另外設定 R2 的 CORS）。"""
    response = get_r2_client().get_object(Bucket=os.getenv('R2_BUCKET_NAME'), Key=key)
    return response['Body'].read(), response.get('ContentType')
