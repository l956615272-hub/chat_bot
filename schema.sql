-- Users
CREATE TABLE IF NOT EXISTS users (
    id INT AUTO_INCREMENT PRIMARY KEY,
    username VARCHAR(50) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_users_username (username)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Bots
CREATE TABLE IF NOT EXISTS bots (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(50) NOT NULL,
    persona TEXT NOT NULL,
    avatar VARCHAR(255)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Conversations
-- user_id is the owner/creator of the conversation.
CREATE TABLE IF NOT EXISTS conversations (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    title VARCHAR(255),
    type ENUM('INDIVIDUAL', 'GROUP') NOT NULL DEFAULT 'INDIVIDUAL',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    INDEX idx_conversations_user_updated (user_id, updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Group members
CREATE TABLE IF NOT EXISTS conversation_members (
    conversation_id INT NOT NULL,
    user_id INT NOT NULL,
    role ENUM('OWNER', 'MEMBER') NOT NULL DEFAULT 'MEMBER',
    joined_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (conversation_id, user_id),
    INDEX idx_conversation_members_user (user_id),
    INDEX idx_conversation_members_conversation_role (conversation_id, role),
    CONSTRAINT fk_conversation_members_conversation
        FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
    CONSTRAINT fk_conversation_members_user
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Group invites
CREATE TABLE IF NOT EXISTS conversation_invites (
    id INT AUTO_INCREMENT PRIMARY KEY,
    conversation_id INT NOT NULL,
    inviter_user_id INT NOT NULL,
    invitee_user_id INT NOT NULL,
    status ENUM('PENDING', 'ACCEPTED', 'REJECTED', 'CANCELED') NOT NULL DEFAULT 'PENDING',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    responded_at DATETIME NULL,
    INDEX idx_conversation_invites_invitee_status (invitee_user_id, status),
    INDEX idx_conversation_invites_conversation_status (conversation_id, status),
    CONSTRAINT fk_conversation_invites_conversation
        FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
    CONSTRAINT fk_conversation_invites_inviter
        FOREIGN KEY (inviter_user_id) REFERENCES users(id) ON DELETE CASCADE,
    CONSTRAINT fk_conversation_invites_invitee
        FOREIGN KEY (invitee_user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Tags
CREATE TABLE IF NOT EXISTS tags (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    name VARCHAR(50) NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    UNIQUE KEY uix_user_tag_name (user_id, name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Conversation-tags relation
CREATE TABLE IF NOT EXISTS conversation_tags (
    conversation_id INT NOT NULL,
    tag_id INT NOT NULL,
    PRIMARY KEY (conversation_id, tag_id),
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
    FOREIGN KEY (tag_id) REFERENCES tags(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Conversation-bots relation
CREATE TABLE IF NOT EXISTS conversation_bots (
    conversation_id INT NOT NULL,
    bot_id INT NOT NULL,
    PRIMARY KEY (conversation_id, bot_id),
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
    FOREIGN KEY (bot_id) REFERENCES bots(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Messages
CREATE TABLE IF NOT EXISTS messages (
    id INT AUTO_INCREMENT PRIMARY KEY,
    conversation_id INT NOT NULL,
    sender_type ENUM('USER', 'BOT') NOT NULL,
    sender_id INT NOT NULL,
    content TEXT NOT NULL,
    status ENUM('SENT', 'FAILED') DEFAULT 'SENT',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
    INDEX idx_messages_conversation_created (conversation_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Keep only one PENDING invite for the same (conversation_id, invitee_user_id).
DROP TRIGGER IF EXISTS trg_conversation_invites_no_dup_pending_ins;
DROP TRIGGER IF EXISTS trg_conversation_invites_no_dup_pending_upd;

DELIMITER $$

CREATE TRIGGER trg_conversation_invites_no_dup_pending_ins
BEFORE INSERT ON conversation_invites
FOR EACH ROW
BEGIN
    IF NEW.status = 'PENDING' THEN
        IF EXISTS (
            SELECT 1
            FROM conversation_invites ci
            WHERE ci.conversation_id = NEW.conversation_id
              AND ci.invitee_user_id = NEW.invitee_user_id
              AND ci.status = 'PENDING'
            LIMIT 1
        ) THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = 'Pending invite already exists for this user in this conversation';
        END IF;
    END IF;
END$$

CREATE TRIGGER trg_conversation_invites_no_dup_pending_upd
BEFORE UPDATE ON conversation_invites
FOR EACH ROW
BEGIN
    IF NEW.status = 'PENDING' THEN
        IF EXISTS (
            SELECT 1
            FROM conversation_invites ci
            WHERE ci.conversation_id = NEW.conversation_id
              AND ci.invitee_user_id = NEW.invitee_user_id
              AND ci.status = 'PENDING'
              AND ci.id <> NEW.id
            LIMIT 1
        ) THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = 'Pending invite already exists for this user in this conversation';
        END IF;
    END IF;
END$$

DELIMITER ;

-- Backfill group owner as member (safe no-op on fresh DB).
INSERT IGNORE INTO conversation_members (conversation_id, user_id, role)
SELECT id, user_id, 'OWNER'
FROM conversations
WHERE type = 'GROUP';

-- Seed bots
INSERT INTO bots (name, persona, avatar) VALUES
('Support Bot', 'You are a helpful customer support agent. Be polite and concise.', NULL),
('Tech Bot', 'You are a technical expert. Explain things in detail with code examples if needed.', NULL),
('Humor Bot', 'You are a funny bot. Make jokes and keep the mood light.', NULL),
('History Bot', 'You are a historian. You love talking about past events.', NULL);
