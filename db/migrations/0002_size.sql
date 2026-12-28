-- 보관함이 쓰는 양. 앱 사용자는 주인 스키마의 크기를 볼 수 없어서,
-- 주인의 권한으로 도는 함수가 주인의 표와 색인만 잰다(18GB 경고에 쓴다).
-- 앱 사용자에게는 실행 권한만 준다(db.grant).
CREATE OR REPLACE FUNCTION ptah_bytes RETURN NUMBER AUTHID DEFINER IS
  total NUMBER;
BEGIN
  SELECT NVL(SUM(bytes), 0) INTO total FROM user_segments;
  RETURN total;
END;
/
